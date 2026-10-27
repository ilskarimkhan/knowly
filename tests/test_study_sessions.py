"""Manual study time has bounded credit, immutable receipts and safe correction."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.db import db, revision
from app.main import app
from app.models import Task
from app.service import add_task, set_status
from app.study_sessions import list_sessions, record, void
from app.tasks import TaskCorrection, correct, view
from tests import test_stage1_privacy as fixture


class StudySessions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixture.Stage1Privacy.asyncSetUp(self)
        with db(write=True) as c:
            self.task = add_task(
                c,
                self.user,
                Task(title="Algebra", duration_minutes=30, deadline="2030-01-10T18:00:00Z"),
            )

    asyncTearDown = fixture.Stage1Privacy.asyncTearDown
    make_document = fixture.Stage1Privacy.make_document

    def snapshot(self):
        with db() as c:
            return view(c, self.user, self.task)

    def log(self, minutes=15, expected=None, request=None, user=None):
        owner = user or self.user
        with db(write=True) as c:
            return record(
                c,
                owner,
                self.task,
                minutes,
                revision(c, owner) if expected is None else expected,
                request or str(uuid4()),
            )

    def revert(self, receipt, expected=None, user=None):
        owner = user or self.user
        with db(write=True) as c:
            return void(
                c,
                owner,
                receipt["session_id"],
                revision(c, owner) if expected is None else expected,
            )

    async def test_partial_record_preserves_task_and_never_auto_completes(self):
        before = self.snapshot()
        first = self.log(12)
        self.assertEqual(
            first["progress"],
            {
                "estimated_minutes": 30,
                "studied_minutes": 12,
                "credited_minutes": 12,
                "remaining_minutes": 18,
            },
        )
        second = self.log(30)
        self.assertEqual(second["credited_minutes"], 18)
        after = self.snapshot()
        self.assertEqual(after["studied_minutes"], 42)
        self.assertEqual(after["credited_minutes"], 30)
        self.assertEqual(after["remaining_minutes"], 0)
        for key in ("title", "minutes", "deadline", "status", "subject", "message_id"):
            self.assertEqual(before[key], after[key])
        extra = self.log(10)
        self.assertEqual(extra["credited_minutes"], 0)
        self.assertEqual(extra["progress"]["studied_minutes"], 52)
        self.assertEqual(self.snapshot()["status"], "scheduled")

    async def test_exact_repeat_is_idempotent_and_changed_input_conflicts(self):
        base = self.snapshot()["revision"]
        first = self.log(15, base, "same")
        again = self.log(15, base, "same")
        self.assertEqual(first, again)
        with self.assertRaises(HTTPException) as caught:
            self.log(16, base, "same")
        self.assertEqual(caught.exception.status_code, 409)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM study_sessions WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )

    async def test_strict_minutes_and_revision_validation(self):
        for value in (0, 481, True, 2.5, "15", None):
            with self.assertRaises(HTTPException) as caught:
                self.log(value)
            self.assertEqual(caught.exception.status_code, 422)
        with self.assertRaises(HTTPException) as caught:
            self.log(15, True)
        self.assertEqual(caught.exception.status_code, 422)

    async def test_stale_revision_and_foreign_owner_cannot_record(self):
        base = self.snapshot()["revision"]
        self.log(5)
        for kwargs, expected in (({"expected": base}, 409), ({"user": self.other}, 404)):
            with self.assertRaises(HTTPException) as caught:
                self.log(**kwargs)
            self.assertEqual(caught.exception.status_code, expected)

    async def test_complete_cancelled_and_review_tasks_reject_new_records(self):
        for state in ("completed", "cancelled", "needs_review"):
            with db(write=True) as c:
                set_status(c, self.user, self.task, state)
            with self.assertRaises(HTTPException) as caught:
                self.log()
            self.assertEqual(caught.exception.status_code, 409)

    async def test_void_is_idempotent_and_restores_only_recorded_credit(self):
        receipt = self.log(20)
        result = self.revert(receipt)
        self.assertEqual(result["status"], "voided")
        self.assertEqual(result["progress"]["remaining_minutes"], 30)
        self.assertEqual(result["progress"]["studied_minutes"], 0)
        revision_after = self.snapshot()["revision"]
        repeated = self.revert(receipt, expected=receipt["recorded_revision"])
        self.assertEqual(repeated["status"], "voided")
        self.assertEqual(self.snapshot()["revision"], revision_after)
        self.assertEqual(self.snapshot()["status"], "scheduled")

    async def test_old_void_cannot_overwrite_later_record_or_content_edit(self):
        first = self.log(5)
        second = self.log(5)
        with self.assertRaises(HTTPException) as caught:
            self.revert(first)
        self.assertEqual(caught.exception.status_code, 409)
        with db(write=True) as c:
            correct(
                c,
                self.user,
                self.task,
                TaskCorrection(expected_revision=revision(c, self.user), title="New topic"),
            )
        with self.assertRaises(HTTPException) as caught:
            self.revert(second)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.snapshot()["title"], "New topic")

    async def test_history_is_bounded_owner_scoped_and_includes_voided_entry(self):
        for _ in range(21):
            self.log(1)
        with db() as c:
            first = list_sessions(c, self.user, self.task)
            second = list_sessions(c, self.user, self.task, 1)
            with self.assertRaises(HTTPException) as caught:
                list_sessions(c, self.other, self.task)
        self.assertEqual(caught.exception.status_code, 404)
        self.assertEqual(len(first["sessions"]), 20)
        self.assertTrue(first["has_more"])
        self.assertEqual(len(second["sessions"]), 1)
        self.assertFalse(second["has_more"])
        self.assertTrue(all("created_at" in row for row in first["sessions"]))
        self.revert(first["sessions"][0])
        with db() as c:
            self.assertEqual(
                list_sessions(c, self.user, self.task)["sessions"][0]["status"], "voided"
            )

    async def test_deleted_task_cascades_session_and_foreign_void_denied(self):
        receipt = self.log()
        with self.assertRaises(HTTPException) as caught:
            self.revert(receipt, user=self.other)
        self.assertEqual(caught.exception.status_code, 404)
        with db(write=True) as c:
            c.execute("DELETE FROM tasks WHERE user_id=? AND id=?", (self.user, self.task))
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM study_sessions WHERE id=?", (receipt["session_id"],)
                ).fetchone()
            )
        with self.assertRaises(HTTPException) as caught:
            self.revert(receipt)
        self.assertEqual(caught.exception.status_code, 404)

    async def test_concurrent_same_revision_only_one_new_record_wins(self):
        base = self.snapshot()["revision"]

        def submit(minutes):
            try:
                return self.log(minutes, base)["status"]
            except HTTPException as error:
                return error.status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit, (10, 15)))
        self.assertCountEqual(results, ["recorded", 409])

    async def test_api_round_trip_strict_body_and_void(self):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        ) as client:
            path = f"/api/tasks/{self.task}/study-sessions"
            base = self.snapshot()["revision"]
            invalid = await client.post(
                path, json={"minutes": True, "expected_revision": base, "request_id": "invalid"}
            )
            self.assertEqual(invalid.status_code, 422, invalid.text)
            result = await client.post(
                path, json={"minutes": 15, "expected_revision": base, "request_id": "api-session"}
            )
            self.assertEqual(result.status_code, 201, result.text)
            receipt = result.json()
            history = await client.get(path)
            self.assertEqual(history.status_code, 200, history.text)
            self.assertEqual(history.json()["sessions"][0]["session_id"], receipt["session_id"])
            undone = await client.post(
                f"/api/study-sessions/{receipt['session_id']}/void",
                json={"expected_revision": receipt["revision"]},
            )
            self.assertEqual(undone.status_code, 200, undone.text)
            self.assertEqual(undone.json()["progress"]["remaining_minutes"], 30)

    async def test_device_mirror_marks_history_unavailable_without_claiming_zero_work(self):
        from unittest.mock import patch

        # Select the test engine first; then emulate device semantics on it.
        with db(write=True) as c:
            c.execute(
                "INSERT INTO device_task_progress VALUES(?,?,?,?,?)",
                (self.user, self.task, 12, 12, 1),
            )
            with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "device"}):
                history = list_sessions(c, self.user, self.task)
        self.assertFalse(history["history_available"])
        self.assertEqual(history["progress"]["studied_minutes"], 12)
        self.assertEqual(history["sessions"], [])


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class StudySessionsPostgreSQL(StudySessions):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        cls.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()
