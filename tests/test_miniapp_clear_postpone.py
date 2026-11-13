"""Remove a task's start constraint without changing its deadline."""

import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.db import db, revision
from tests import test_plan_export as fixtures
from tests.test_miniapp import signed


class MiniClearPostpone(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.PlanExport.asyncSetUp
    asyncTearDown = fixtures.PlanExport.asyncTearDown
    source = fixtures.PlanExport.source

    async def test_start_constraint_can_be_cleared_with_revision_and_receipt(self):
        base = f"/mini/{self.bot}"
        with db() as c:
            current = revision(c, self.user)
        start = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        moved = await self.client.post(
            base + "/task/postpone",
            json={
                "init_data": self.init,
                "task_id": self.task,
                "expected_revision": current,
                "request_id": str(uuid4()),
                "not_before": start,
            },
        )
        self.assertEqual(moved.status_code, 200, moved.text)
        state = await self.client.post(base + "/data", json={"init_data": self.init})
        item = next(t for t in state.json()["tasks"] if t["id"] == self.task)
        self.assertIsNotNone(item["not_before"])
        deadline = item["deadline"]
        body = {
            "init_data": self.init,
            "task_id": self.task,
            "expected_revision": state.json()["revision"],
            "request_id": str(uuid4()),
        }
        stale = await self.client.post(
            base + "/task/clear-postpone", json={**body, "expected_revision": current}
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        denied = await self.client.post(
            base + "/task/clear-postpone",
            json={**body, "init_data": signed("123:test-token", uid=88)},
        )
        self.assertEqual(denied.status_code, 403, denied.text)
        result = await self.client.post(base + "/task/clear-postpone", json=body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "private, no-store")
        replay = await self.client.post(base + "/task/clear-postpone", json=body)
        self.assertEqual(replay.json()["action_id"], result.json()["action_id"])
        after = await self.client.post(base + "/data", json={"init_data": self.init})
        item = next(t for t in after.json()["tasks"] if t["id"] == self.task)
        self.assertIsNone(item["not_before"])
        self.assertEqual(item["deadline"], deadline)

    async def test_revoked_source_cannot_be_changed(self):
        with db(write=True) as c:
            current = revision(c, self.user)
            c.execute(
                "UPDATE artifact_origins SET origin_kind='unverified' WHERE user_id=? AND artifact_kind='task' AND artifact_id=?",
                (self.user, self.task),
            )
        response = await self.client.post(
            f"/mini/{self.bot}/task/clear-postpone",
            json={
                "init_data": self.init,
                "task_id": self.task,
                "expected_revision": current,
                "request_id": str(uuid4()),
            },
        )
        self.assertEqual(response.status_code, 403, response.text)
