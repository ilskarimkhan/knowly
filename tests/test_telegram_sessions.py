"""Real webhook/queue flow for manual partial progress, with Telegram mocked."""

import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.db import db
from app.telegram_ui import parse_action
from tests import test_telegram_partial_actions as actions
from tests import test_telegram_ui as fixture


class SessionUI(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.TelegramUI.asyncSetUp
    asyncTearDown = fixture.TelegramUI.asyncTearDown
    post = fixture.TelegramUI.post
    message = fixture.TelegramUI.message
    callback = fixture.TelegramUI.callback
    drain = fixture.TelegramUI.drain
    control = actions.PartialActionsUI.control

    async def task(self, minutes=60):
        response = await self.client.post(
            "/api/tasks",
            json={
                "title": "Пифагор",
                "duration_minutes": minutes,
                "deadline": "2030-01-10T12:00:00Z",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def text(self):
        return self.sent.call_args.args[3]

    async def detail(self, task):
        response = await self.client.get("/api/tasks/" + task)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def controls(self):
        values = []
        for row in self.sent.call_args.kwargs["reply_markup"]["inline_keyboard"]:
            for item in row:
                value = item["callback_data"]
                self.assertLessEqual(len(value.encode()), 64)
                self.assertIsNotNone(parse_action(value), value)
                values.append(value[2:])
        return values

    async def log(self, task, minutes):
        await self.callback("lp:" + task)
        record = self.control("lc:").split(":")
        record[1] = str(minutes)
        value = ":".join(record)
        await self.callback(value)
        await self.drain()
        return value

    async def test_partial_log_and_same_button_twice_do_not_call_ai(self):
        task = await self.task()
        with patch("app.ai.ai.generate", new_callable=AsyncMock) as ai:
            await self.callback("t:" + task)
            self.assertIn("lp:" + task, self.controls())
            await self.callback("lp:" + task)
            self.controls()
            self.assertIn("Занимался: 25 мин", self.text())
            record = self.control("lc:")
            await self.callback(record)
            await self.drain()
            self.assertIn("Осталось по оценке: 35 мин", self.text())
            self.controls()
            await self.callback(record)
            await self.drain()
            detail = await self.detail(task)
            self.assertEqual(
                (
                    detail["minutes"],
                    detail["studied_minutes"],
                    detail["remaining_minutes"],
                    detail["status"],
                ),
                (60, 25, 35, "scheduled"),
            )
            with db() as c:
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) AS n FROM study_sessions WHERE user_id=?", (self.user,)
                    ).fetchone()["n"],
                    1,
                )
            ai.assert_not_awaited()

    async def test_picker_does_not_write_and_allows_precise_minutes(self):
        task = await self.task()
        await self.callback("lp:" + task)
        plus_one = next(value for value in self.controls() if value.startswith("lm:26:"))
        await self.callback(plus_one)
        self.assertIn("Занимался: 26 мин", self.text())
        await self.callback("t:" + task)
        detail = await self.detail(task)
        self.assertEqual(detail["remaining_minutes"], 60)
        with db() as c:
            self.assertIsNone(
                c.execute("SELECT id FROM study_sessions WHERE user_id=?", (self.user,)).fetchone()
            )

    async def test_zero_remaining_does_not_complete_task(self):
        task = await self.task(30)
        await self.log(task, 45)
        detail = await self.detail(task)
        self.assertEqual(
            (
                detail["minutes"],
                detail["studied_minutes"],
                detail["credited_minutes"],
                detail["remaining_minutes"],
                detail["status"],
            ),
            (30, 45, 30, 0, "scheduled"),
        )
        self.assertIn("подтвердите выполнение", self.text())
        await self.callback("t:" + task)
        self.assertIn("Подтвердите выполнение отдельно", self.text())
        await self.callback(self.control("ts:c:"))
        await self.drain()
        self.assertEqual((await self.detail(task))["status"], "completed")

    async def test_void_restores_remaining_preserves_deadline_and_history(self):
        task = await self.task()
        before = await self.detail(task)
        await self.log(task, 25)
        undo = self.control("lv:")
        await self.callback(undo)
        await self.drain()
        await self.callback(undo)
        await self.drain()
        after = await self.detail(task)
        self.assertEqual(
            (after["remaining_minutes"], after["studied_minutes"], after["deadline"]),
            (60, 0, before["deadline"]),
        )
        await self.callback("lh:0:" + task)
        self.assertIn("отменено", self.text())

    async def test_stale_different_buttons_and_old_void_do_not_overwrite(self):
        task = await self.task()
        record = await self.log(task, 25)
        undo = self.control("lv:")
        changed = record.split(":")
        changed[1] = "45"
        await self.callback(":".join(changed))
        await self.drain()
        self.assertEqual((await self.detail(task))["remaining_minutes"], 35)
        before = await self.detail(task)
        response = await self.client.patch(
            "/api/tasks/" + task,
            json={"expected_revision": before["revision"], "title": "Изменённая задача"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        await self.callback(undo)
        await self.drain()
        after = await self.detail(task)
        self.assertEqual((after["remaining_minutes"], after["title"]), (35, "Изменённая задача"))

    async def test_foreign_private_chat_and_unbinding_do_not_record(self):
        task = await self.task()
        await self.callback("lp:" + task)
        record = self.control("lc:")
        self.sent.reset_mock()
        await self.callback(record, actor=88, channel=88)
        await self.drain()
        self.sent.assert_not_awaited()
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.source,))
        await self.callback(record)
        await self.drain()
        self.assertEqual((await self.detail(task))["remaining_minutes"], 60)


class Grammar(unittest.TestCase):
    def test_session_callback_bounds_and_navigation_partition(self):
        from app.telegram_sessions import navigation, recognizes

        ident = str(uuid4())
        for value in (
            f"lp:{ident}",
            f"lh:0:{ident}",
            f"lm:480:123456789012:{ident}",
            f"lc:1:0:{ident}",
            f"lv:100:{ident}",
        ):
            self.assertTrue(recognizes(value), value)
            self.assertEqual(parse_action("k:" + value), value)
        for value in (
            "lp",
            f"lc:0:1:{ident}",
            f"lc:481:1:{ident}",
            f"lm:01:1:{ident}",
            f"lm:25:-1:{ident}",
            f"lh:100001:{ident}",
        ):
            self.assertFalse(recognizes(value), value)
        self.assertTrue(navigation(f"lm:25:1:{ident}"))
        self.assertFalse(navigation(f"lc:25:1:{ident}"))
