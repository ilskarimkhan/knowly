"""Mini App corrections require current revisions and authorized task origins."""

import unittest
from uuid import uuid4

from app.db import db
from tests import test_plan_export as fixtures
from tests.test_miniapp import signed


class MiniTaskCorrection(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.PlanExport.asyncSetUp
    asyncTearDown = fixtures.PlanExport.asyncTearDown
    source = fixtures.PlanExport.source

    async def post(self, path, **fields):
        return await self.client.post(
            f"/mini/{self.bot}/task/{path}",
            json={"init_data": self.init, "task_id": self.task, **fields},
        )

    async def test_edit_conflict_and_auth(self):
        details = await self.post("details")
        self.assertEqual(details.status_code, 200, details.text)
        self.assertEqual(details.headers["cache-control"], "private, no-store")
        initial = details.json()
        data = {
            "expected_revision": initial["revision"],
            "title": "Новая задача",
            "duration_minutes": 55,
            "deadline": "2030-11-20T18:00:00+05:00",
        }
        result = await self.post("correct", **data)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["title"], data["title"])
        self.assertEqual(result.json()["minutes"], 55)
        self.assertEqual(result.json()["status"], initial["status"])
        stale = await self.post("correct", **data)
        self.assertEqual(stale.status_code, 409, stale.text)
        denied = await self.post("details", init_data=signed("123:test-token", uid=88))
        self.assertEqual(denied.status_code, 403, denied.text)
        missing = await self.post("details", task_id=str(uuid4()))
        self.assertEqual(missing.status_code, 404, missing.text)

    async def test_validation_and_revoked_origin(self):
        details = (await self.post("details")).json()
        for changes in (
            {},
            {"title": "  "},
            {"title": None},
            {"duration_minutes": True},
            {"deadline": "2030-11-20T18:00:00"},
        ):
            result = await self.post("correct", expected_revision=details["revision"], **changes)
            self.assertEqual(result.status_code, 422, result.text)
        with db(write=True) as c:
            c.execute(
                "UPDATE artifact_origins SET origin_kind='unverified' WHERE user_id=? AND artifact_kind='task' AND artifact_id=?",
                (self.user, self.task),
            )
        denied = await self.post("details")
        self.assertEqual(denied.status_code, 403, denied.text)
        denied = await self.post("correct", expected_revision=details["revision"], title="Изменить")
        self.assertEqual(denied.status_code, 403, denied.text)
