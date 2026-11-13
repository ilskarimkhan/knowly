"""Task creation retries bind all inputs and never recreate deleted tasks."""

import unittest
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

from app.db import db, revision
from app.models import Task
from app.service import add_task
from app.tasks import TaskCorrection, correct
from tests import test_plan_export as fixtures


class MiniTaskCreateReceipt(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.PlanExport.asyncSetUp
    asyncTearDown = fixtures.PlanExport.asyncTearDown
    source = fixtures.PlanExport.source

    async def test_retry_after_revision_change_conflicts_and_deleted_task(self):
        with db(write=True) as c:
            base_revision = revision(c, self.user)
        body = {
            "init_data": self.init,
            "request_id": str(uuid4()),
            "expected_revision": base_revision,
            "title": "Проверить физику",
            "subject": "Физика",
            "duration_minutes": 45,
            "deadline": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
            "exam_weight": 0.2,
        }
        url = f"/mini/{self.bot}/task/create"
        first = await self.client.post(url, json=body)
        self.assertEqual(first.status_code, 201, first.text)
        ident = first.json()["id"]
        replay = await self.client.post(url, json=body)
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json()["id"], ident)
        for changed in (
            {"deadline": (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()},
            {"subject": "Математика"},
            {"exam_weight": 0.8},
            {"expected_revision": None},
        ):
            response = await self.client.post(url, json={**body, **changed})
            self.assertEqual(response.status_code, 409, response.text)
        with db(write=True) as c:
            correct(
                c,
                self.user,
                ident,
                TaskCorrection(expected_revision=revision(c, self.user), title="Новое название"),
            )
        replay = await self.client.post(url, json=body)
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json()["title"], "Новое название")
        with db(write=True) as c:
            c.execute("DELETE FROM tasks WHERE user_id=? AND id=?", (self.user, ident))
        self.assertEqual((await self.client.post(url, json=body)).status_code, 409)
        with db() as c:
            self.assertIsNone(c.execute("SELECT id FROM tasks WHERE id=?", (ident,)).fetchone())

    async def test_legacy_task_without_receipt_fails_closed(self):
        request = str(uuid4())
        ident = str(uuid5(NAMESPACE_URL, f"knowly:mini-task:{self.user}:{request}"))
        deadline = datetime.now(timezone.utc) + timedelta(days=3)
        with db(write=True) as c:
            add_task(
                c,
                self.user,
                Task(title="Ранее созданная", duration_minutes=30, deadline=deadline),
                task_id=ident,
            )
        response = await self.client.post(
            f"/mini/{self.bot}/task/create",
            json={
                "init_data": self.init,
                "request_id": request,
                "title": "Ранее созданная",
                "duration_minutes": 30,
                "deadline": deadline.isoformat(),
            },
        )
        self.assertEqual(response.status_code, 409, response.text)
