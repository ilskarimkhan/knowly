"""Mini App cancellation and undo keep task ownership and source protections."""

import unittest
from uuid import uuid4

from app.db import db
from tests import test_plan_export as fixtures
from tests.test_miniapp import signed


class MiniCancelUndo(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.PlanExport.asyncSetUp
    asyncTearDown = fixtures.PlanExport.asyncTearDown
    source = fixtures.PlanExport.source

    async def call(self, path, **fields):
        return await self.client.post(
            f"/mini/{self.bot}/task/{path}", json={"init_data": self.init, **fields}
        )

    async def test_cancel_retry_and_undo(self):
        before = (await self.call("details", task_id=self.task)).json()
        body = {
            "task_id": self.task,
            "expected_revision": before["revision"],
            "request_id": str(uuid4()),
        }
        cancelled = await self.call("cancel", **body)
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        result = cancelled.json()
        self.assertTrue(result["undo_available"])
        listed = await self.call("cancelled")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.headers["cache-control"], "private, no-store")
        self.assertEqual(listed.json()["items"][0]["id"], self.task)
        replay = await self.call("cancel", **body)
        self.assertEqual(replay.json()["action_id"], result["action_id"])
        request = {"action_id": result["action_id"], "expected_revision": result["after_revision"]}
        denied = await self.call("undo", **request, init_data=signed("123:test-token", uid=88))
        self.assertEqual(denied.status_code, 403, denied.text)
        restored = await self.call("undo", **request)
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.headers["cache-control"], "private, no-store")
        self.assertEqual(restored.json()["status"], "undone")
        self.assertEqual((await self.call("undo", **request)).json()["status"], "undone")
        after = (await self.call("details", task_id=self.task)).json()
        self.assertEqual(after["status"], before["status"])
        self.assertEqual(after["deadline"], before["deadline"])

    async def test_changed_revision_and_revoked_source_block_undo(self):
        before = (await self.call("details", task_id=self.task)).json()
        result = (
            await self.call(
                "cancel",
                task_id=self.task,
                expected_revision=before["revision"],
                request_id=str(uuid4()),
            )
        ).json()
        undo = {"action_id": result["action_id"], "expected_revision": result["after_revision"]}
        stale = await self.call("undo", **{**undo, "expected_revision": before["revision"]})
        self.assertEqual(stale.status_code, 409, stale.text)
        with db(write=True) as c:
            c.execute(
                "UPDATE artifact_origins SET origin_kind='unverified' WHERE user_id=? AND artifact_kind='task' AND artifact_id=?",
                (self.user, self.task),
            )
        denied = await self.call("undo", **undo)
        self.assertEqual(denied.status_code, 403, denied.text)
        denied = await self.call("cancelled")
        self.assertEqual(denied.status_code, 403, denied.text)
        denied = await self.call(
            "cancel",
            task_id=self.task,
            expected_revision=result["after_revision"],
            request_id=str(uuid4()),
        )
        self.assertEqual(denied.status_code, 403, denied.text)
        missing = await self.call(
            "undo", action_id=str(uuid4()), expected_revision=result["after_revision"]
        )
        self.assertEqual(missing.status_code, 404, missing.text)

    async def test_restore_from_cancelled_list(self):
        before = (await self.call("details", task_id=self.task)).json()
        cancelled = await self.call(
            "cancel",
            task_id=self.task,
            expected_revision=before["revision"],
            request_id=str(uuid4()),
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        item = (await self.call("cancelled")).json()["items"][0]
        restored = await self.call(
            "restore",
            task_id=item["id"],
            expected_revision=item["revision"],
            request_id=str(uuid4()),
        )
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual((await self.call("cancelled")).json()["items"], [])
        self.assertEqual(
            (await self.call("details", task_id=self.task)).json()["status"], "scheduled"
        )
