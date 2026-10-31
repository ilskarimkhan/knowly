"""Webhook integration for partial acceptance, postponement and safe undo."""

import json
import unittest

from app.db import db
from tests import test_telegram_ui as fixtures


class PartialActionsUI(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.TelegramUI.asyncSetUp
    asyncTearDown = fixtures.TelegramUI.asyncTearDown
    post = fixtures.TelegramUI.post
    message = fixtures.TelegramUI.message
    callback = fixtures.TelegramUI.callback
    drain = fixtures.TelegramUI.drain
    proposal = fixtures.TelegramUI.proposal

    def control(self, prefix):
        return next(
            item["callback_data"][2:]
            for row in self.sent.call_args.kwargs["reply_markup"]["inline_keyboard"]
            for item in row
            if item["callback_data"].startswith("k:" + prefix)
        )

    async def test_partial_accept_correct_remaining_and_no_duplicate(self):
        ident = self.proposal()
        with db(write=True) as c:
            value = json.loads(
                c.execute("SELECT actions FROM proposals WHERE id=?", (ident,)).fetchone()[
                    "actions"
                ]
            )
            value["actions"].append(
                {
                    "tool": "create_task",
                    "task": {"title": "Уточнить", "deadline": None, "duration_minutes": None},
                }
            )
            c.execute("UPDATE proposals SET actions=? WHERE id=?", (json.dumps(value), ident))
        await self.callback("e:0:" + ident)
        first = self.control("pa:")
        await self.callback(first)
        await self.drain()
        proposal = (await self.client.get(f"/api/agent/proposals/{ident}")).json()
        self.assertEqual(proposal["action_states"], ["applied", "pending"])
        self.assertEqual(len((await self.client.get("/api/tasks")).json()), 1)
        response = await self.client.patch(
            f"/api/agent/proposals/{ident}/actions/1",
            json={
                "expected_version": proposal["version"],
                "deadline": "2030-01-10T12:00:00Z",
                "duration_minutes": 25,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        await self.callback(f"pa:1:{response.json()['version']}:{ident}")
        await self.drain()
        await self.callback(first)
        await self.drain()
        self.assertEqual(len((await self.client.get("/api/tasks")).json()), 2)

    async def task(self):
        response = await self.client.post(
            "/api/tasks",
            json={"title": "Учиться", "duration_minutes": 30, "deadline": "2030-01-10T12:00:00Z"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    async def test_complete_and_undo_through_buttons(self):
        task = await self.task()
        await self.callback("t:" + task)
        await self.callback(self.control("ts:"))
        await self.drain()
        undo = self.control("u:")
        self.assertEqual(
            (await self.client.get("/api/tasks/" + task)).json()["status"], "completed"
        )
        await self.callback(undo)
        await self.drain()
        await self.callback(undo)
        await self.drain()
        self.assertEqual(
            (await self.client.get("/api/tasks/" + task)).json()["status"], "scheduled"
        )

    async def test_cancel_and_undo_through_buttons(self):
        task = await self.task()
        await self.callback("t:" + task)
        cancel_btn = self.control("ts:x:")
        await self.callback(cancel_btn)
        await self.drain()
        self.assertEqual(
            (await self.client.get("/api/tasks/" + task)).json()["status"], "cancelled"
        )
        undo = self.control("u:")
        await self.callback(undo)
        await self.drain()
        self.assertEqual(
            (await self.client.get("/api/tasks/" + task)).json()["status"], "scheduled"
        )

    async def test_postpone_and_undo_preserve_hard_deadline(self):
        task = await self.task()
        before = (await self.client.get("/api/tasks/" + task)).json()
        await self.callback("mv:" + task)
        await self.callback(self.control("mt:"))
        await self.drain()
        undo = self.control("u:")
        moved = (await self.client.get("/api/tasks/" + task)).json()
        self.assertIsNotNone(moved["not_before"])
        self.assertEqual(moved["deadline"], before["deadline"])
        await self.callback(undo)
        await self.drain()
        restored = (await self.client.get("/api/tasks/" + task)).json()
        self.assertIsNone(restored["not_before"])
        self.assertEqual(restored["deadline"], before["deadline"])

    async def test_old_undo_does_not_overwrite_later_edit(self):
        task = await self.task()
        await self.callback("t:" + task)
        await self.callback(self.control("ts:"))
        await self.drain()
        undo = self.control("u:")
        before = (await self.client.get("/api/tasks/" + task)).json()
        response = await self.client.patch(
            "/api/tasks/" + task,
            json={"expected_revision": before["revision"], "title": "Новое название"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        await self.callback(undo)
        await self.drain()
        after = (await self.client.get("/api/tasks/" + task)).json()
        self.assertEqual(after["title"], "Новое название")
        self.assertEqual(after["status"], "completed")

    async def test_api_selection_validates_indices_and_task_action_receipt(self):
        ident = self.proposal()
        url = f"/api/agent/proposals/{ident}/apply-selected"
        invalid = await self.client.post(url, json={"indices": [True], "expected_version": 0})
        self.assertEqual(invalid.status_code, 422)
        accepted = await self.client.post(url, json={"indices": [0], "expected_version": 0})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        again = await self.client.post(url, json={"indices": [0], "expected_version": 0})
        self.assertEqual(again.json()["task_ids"], accepted.json()["task_ids"])
        task = accepted.json()["task_ids"][0]
        current = (await self.client.get("/api/tasks/" + task)).json()
        result = await self.client.post(
            f"/api/tasks/{task}/actions",
            json={
                "kind": "complete",
                "expected_revision": current["revision"],
                "request_id": "api-complete",
            },
        )
        self.assertEqual(result.status_code, 200, result.text)
        latest = (await self.client.get("/api/task-actions/latest")).json()
        self.assertEqual(latest["action_id"], result.json()["action_id"])
        undone = await self.client.post(
            f"/api/task-actions/{latest['action_id']}/undo",
            json={"expected_revision": latest["revision"]},
        )
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(
            (await self.client.get("/api/tasks/" + task)).json()["status"], "scheduled"
        )
