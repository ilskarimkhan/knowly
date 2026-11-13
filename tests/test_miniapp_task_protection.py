"""Task views and transitions honor source access and local-time boundaries."""

import unittest
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from app.db import db, revision
from app.miniapp import task_deadline_utc
from app.models import Task
from app.service import add_task
from tests import test_plan_export as fixtures


class MiniTaskProtection(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.PlanExport.asyncSetUp
    asyncTearDown = fixtures.PlanExport.asyncTearDown
    source = fixtures.PlanExport.source

    async def test_hidden_task_is_redacted_and_all_actions_recheck_origin(self):
        with db(write=True) as c:
            other = add_task(
                c,
                self.user,
                Task(
                    title="Разрешённая",
                    duration_minutes=30,
                    deadline=datetime(2035, 1, 1, tzinfo=timezone.utc),
                ),
            )
            current = revision(c, self.user)
            c.execute(
                "UPDATE artifact_origins SET origin_kind='unverified' WHERE user_id=? AND artifact_kind='task' AND artifact_id=?",
                (self.user, self.task),
            )
        result = await self.client.post(f"/mini/{self.bot}/data", json={"init_data": self.init})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["tasks_hidden"])
        self.assertNotIn(self.title, result.text)
        self.assertIn(other, [task["id"] for task in result.json()["tasks"]])
        for action in ("complete", "restore", "cancel", "postpone", "clear-postpone"):
            body = {
                "init_data": self.init,
                "task_id": self.task,
                "expected_revision": current,
                "request_id": str(uuid4()),
            }
            if action == "postpone":
                body["not_before"] = "2030-01-01T00:00:00+00:00"
            denied = await self.client.post(f"/mini/{self.bot}/task/{action}", json=body)
            self.assertEqual(denied.status_code, 403, (action, denied.text))


class DeadlineTimezones(unittest.TestCase):
    def test_local_time_and_explicit_offset(self):
        self.assertEqual(
            task_deadline_utc("2030-01-02T18:00", "Asia/Qyzylorda").isoformat(),
            "2030-01-02T13:00:00+00:00",
        )
        self.assertEqual(
            task_deadline_utc("2030-11-03T01:30-05:00", "America/New_York").isoformat(),
            "2030-11-03T06:30:00+00:00",
        )

    def test_dst_gap_and_overlap_rejected(self):
        for date in ("2030-03-10T02:30", "2030-11-03T01:30"):
            with self.assertRaises(HTTPException) as err:
                task_deadline_utc(date, "America/New_York")
            self.assertEqual(err.exception.status_code, 422)
            self.assertEqual(err.exception.detail["code"], "INVALID_LOCAL_TASK_TIME")
        with self.assertRaises(HTTPException):
            task_deadline_utc("2030-01-01T18:00", "Invalid/Zone")


class MiniTaskLifecycle(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.PlanExport.asyncSetUp
    asyncTearDown = fixtures.PlanExport.asyncTearDown
    source = fixtures.PlanExport.source

    async def test_create_edit_postpone_complete_restore_cancel_undo(self):
        from datetime import timedelta

        url = f"/mini/{self.bot}"

        async def post(path, **values):
            response = await self.client.post(
                url + "/task/" + path, json={"init_data": self.init, **values}
            )
            self.assertIn(response.status_code, (200, 201), (path, response.text))
            return response.json()

        with db() as c:
            current = revision(c, self.user)
        deadline = (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()
        created = await post(
            "create",
            title="Жизненный цикл",
            subject="Физика",
            duration_minutes=45,
            deadline=deadline,
            request_id=str(uuid4()),
            expected_revision=current,
        )
        ident = created["id"]
        detail = await post("details", task_id=ident)
        updated = await post(
            "correct",
            task_id=ident,
            expected_revision=detail["revision"],
            title="Изменённая задача",
        )
        self.assertEqual(updated["title"], "Изменённая задача")

        def fields(rev):
            return {"task_id": ident, "expected_revision": rev, "request_id": str(uuid4())}

        start = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        postponed = await post("postpone", **fields(updated["revision"]), not_before=start)
        cleared = await post("clear-postpone", **fields(postponed["revision"]))
        completed = await post("complete", **fields(cleared["revision"]))
        self.assertEqual((await post("details", task_id=ident))["status"], "completed")
        restored = await post("restore", **fields(completed["revision"]))
        cancelled = await post("cancel", **fields(restored["revision"]))
        self.assertIn(ident, [item["id"] for item in (await post("cancelled"))["items"]])
        undone = await post(
            "undo", action_id=cancelled["action_id"], expected_revision=cancelled["after_revision"]
        )
        self.assertEqual(undone["status"], "undone")
        final = await post("details", task_id=ident)
        self.assertEqual(final["status"], "scheduled")
        self.assertEqual(final["deadline"], updated["deadline"])
        self.assertIsNone(final["not_before"])
