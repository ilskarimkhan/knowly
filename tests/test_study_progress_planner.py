"""Confirmed study work changes future allocation, never saved history/status."""

import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from app.db import db, revision
from app.models import Schedule, Task
from app.planner import make_plan, plan_period, tasks_for
from app.service import add_task, save_schedule
from app.study_sessions import record, void
from app.tasks import TaskCorrection, correct, view


class StudyProgressPlanner(unittest.TestCase):
    def backend_settings(self):
        return {"KNOWLY_MODE": "local", "KNOWLY_NODE_ROLE": "device"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_AUTH_MODE": "local",
                **self.backend_settings(),
            },
            clear=True,
        )
        self.env.start()
        self.user = str(uuid4())
        self.day = date(2030, 1, 7)
        self.now = datetime(2030, 1, 7, 8, tzinfo=timezone.utc)
        with db(write=True) as c:
            c.execute("INSERT INTO users VALUES(?,?)", (self.user, "progress-" + self.user))
            self.task = add_task(
                c,
                self.user,
                Task(title="Учебная задача", duration_minutes=90, deadline="2030-01-10T18:00:00Z"),
            )
            save_schedule(
                c,
                self.user,
                Schedule(
                    timezone="UTC",
                    available_windows=[
                        {"weekday": day, "start": "09:00", "end": "12:00"} for day in range(5)
                    ],
                ),
            )

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def log(self, minutes):
        with db(write=True) as c:
            return record(c, self.user, self.task, minutes, revision(c, self.user), str(uuid4()))

    def current(self):
        with db(read_only=True) as c:
            return view(c, self.user, self.task)

    def plan(self, count=1, now=None):
        with db(write=True) as c:
            return plan_period(c, self.user, self.day, count=count, now=now or self.now)

    def allocated(self, plans):
        return sum(
            step["duration_minutes"]
            for plan in plans
            for step in plan["steps"]
            if step["task_id"] == self.task
        )

    def test_logged_partial_work_reduces_plan_without_changing_estimate(self):
        self.assertEqual(self.allocated(self.plan()), 90)
        self.log(25)
        task = self.current()
        self.assertEqual(
            (
                task["minutes"],
                task["studied_minutes"],
                task["credited_minutes"],
                task["remaining_minutes"],
            ),
            (90, 25, 25, 65),
        )
        self.assertEqual(self.allocated(self.plan()), 65)
        self.assertEqual(task["status"], "scheduled")

    def test_all_credited_and_extra_practice_never_complete_task(self):
        self.log(120)
        task = self.current()
        self.assertEqual(
            (task["studied_minutes"], task["credited_minutes"], task["remaining_minutes"]),
            (120, 90, 0),
        )
        extra = self.log(15)
        self.assertEqual(extra["credited_minutes"], 0)
        self.assertEqual(self.current()["studied_minutes"], 135)
        self.assertEqual(self.current()["status"], "scheduled")
        self.assertEqual(self.allocated(self.plan(count=3)), 0)

    def test_void_restores_estimated_remaining_and_reallocates(self):
        session = self.log(25)
        self.assertEqual(self.allocated(self.plan()), 65)
        with db(write=True) as c:
            void(c, self.user, session["session_id"], revision(c, self.user))
        self.assertEqual(self.current()["remaining_minutes"], 90)
        self.assertEqual(self.current()["studied_minutes"], 0)
        self.assertEqual(self.allocated(self.plan()), 90)

    def test_current_saved_reservations_subtract_from_remaining_only_once(self):
        self.log(25)
        first = self.plan()[0]
        first["steps"] = first["steps"][:1]  # Reserve 45 of the remaining 65.
        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO plans VALUES(?,?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    self.day.isoformat(),
                    1,
                    revision(c, self.user),
                    json.dumps(first),
                ),
            )
        self.assertEqual(self.allocated(self.plan(count=3)), 65)
        self.log(10)
        self.assertEqual(self.allocated(self.plan(count=3)), 55)
        with db(read_only=True) as c:
            self.assertEqual(
                json.loads(
                    c.execute("SELECT content FROM plans WHERE id=?", (ident,)).fetchone()[
                        "content"
                    ]
                ),
                first,
            )

    def test_long_task_multiday_allocation_with_partial_logging(self):
        with db(write=True) as c:
            long_task = add_task(
                c,
                self.user,
                Task(title="Длинный проект", duration_minutes=180, deadline="2030-01-11T18:00:00Z"),
            )
        days = self.plan(count=3)
        total_long = sum(
            s["duration_minutes"] for d in days for s in d["steps"] if s["task_id"] == long_task
        )
        self.assertEqual(total_long, 180)
        with db(write=True) as c:
            record(c, self.user, long_task, 60, revision(c, self.user), str(uuid4()))
        with db(read_only=True) as c:
            t_after = view(c, self.user, long_task)
        self.assertEqual(t_after["minutes"], 180)
        self.assertEqual(t_after["credited_minutes"], 60)
        self.assertEqual(t_after["remaining_minutes"], 120)
        days_after = self.plan(count=3)
        total_after = sum(
            s["duration_minutes"]
            for d in days_after
            for s in d["steps"]
            if s["task_id"] == long_task
        )
        self.assertEqual(total_after, 120)

    def test_estimate_correction_preserves_ledger_and_clamps_at_zero(self):
        self.log(60)
        with db(write=True) as c:
            after = correct(
                c,
                self.user,
                self.task,
                TaskCorrection(expected_revision=revision(c, self.user), duration_minutes=30),
            )
        self.assertEqual(
            (after["minutes"], after["credited_minutes"], after["remaining_minutes"]), (30, 60, 0)
        )
        self.assertEqual(after["status"], "scheduled")
        self.assertEqual(self.allocated(self.plan()), 0)
        with db(write=True) as c:
            after = correct(
                c,
                self.user,
                self.task,
                TaskCorrection(expected_revision=revision(c, self.user), duration_minutes=120),
            )
        self.assertEqual(after["remaining_minutes"], 60)
        self.assertEqual(self.allocated(self.plan()), 60)

    def test_time_passing_and_expired_saved_steps_do_not_credit_work(self):
        first = self.plan()[0]
        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO plans VALUES(?,?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    self.day.isoformat(),
                    1,
                    revision(c, self.user),
                    json.dumps(first),
                ),
            )
        later = datetime(2030, 1, 7, 10, 30, tzinfo=timezone.utc)
        self.plan(now=later)
        task = self.current()
        self.assertEqual(
            (task["studied_minutes"], task["remaining_minutes"], task["status"]),
            (0, 90, "scheduled"),
        )
        with db(read_only=True) as c:
            self.assertEqual(
                json.loads(
                    c.execute("SELECT content FROM plans WHERE id=?", (ident,)).fetchone()[
                        "content"
                    ]
                ),
                first,
            )

    def test_progress_does_not_stale_materials_or_credit_other_task(self):
        resource = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)", (resource, self.user, self.task, "{}")
            )
            other = add_task(
                c,
                self.user,
                Task(
                    title="Новая версия задания",
                    duration_minutes=90,
                    deadline="2030-01-10T18:00:00Z",
                ),
            )
        self.log(25)
        self.assertFalse(self.current()["study_materials_may_be_outdated"])
        with db(read_only=True) as c:
            self.assertEqual(view(c, self.user, other)["remaining_minutes"], 90)
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM changes WHERE user_id=? AND kind='task.content_updated'",
                    (self.user,),
                ).fetchone()
            )

    def test_postpone_checks_remaining_instead_of_original_estimate(self):
        from app.task_actions import perform

        self.log(60)
        start = datetime.now(timezone.utc) + timedelta(hours=1)
        with db(write=True) as c:
            correct(
                c,
                self.user,
                self.task,
                TaskCorrection(
                    expected_revision=revision(c, self.user), deadline=start + timedelta(minutes=40)
                ),
            )
            result = perform(
                c, self.user, self.task, "postpone", revision(c, self.user), "remaining-fits", start
            )
        self.assertEqual(result["kind"], "postpone")
        self.assertEqual(self.current()["remaining_minutes"], 30)

    def test_zero_remaining_does_not_allow_postponement_at_deadline(self):
        from app.task_actions import perform

        self.log(90)
        deadline = datetime.fromisoformat(self.current()["deadline"])
        with self.assertRaises(HTTPException) as caught, db(write=True) as c:
            perform(
                c,
                self.user,
                self.task,
                "postpone",
                revision(c, self.user),
                "zero-at-deadline",
                deadline,
            )
        self.assertEqual(caught.exception.status_code, 422)
        self.assertIsNone(self.current()["not_before"])

    def test_pure_planner_preserves_old_input_contract(self):
        schedule = Schedule(
            timezone="UTC", available_windows=[{"weekday": 0, "start": "09:00", "end": "12:00"}]
        )
        task = {
            "id": "manual",
            "title": "Original estimate",
            "minutes": 90,
            "deadline": "2030-01-10T18:00:00Z",
        }
        before = make_plan(schedule, [task], self.day, now=self.now)
        after = make_plan(schedule, [{**task, "remaining_minutes": 20}], self.day, now=self.now)
        self.assertEqual(sum(s["duration_minutes"] for s in before["steps"]), 90)
        self.assertEqual(sum(s["duration_minutes"] for s in after["steps"]), 20)

    def test_device_mirror_replaces_local_zero_and_planner_uses_it(self):
        with db(write=True) as c:
            c.execute(
                "INSERT INTO device_task_progress VALUES(?,?,?,?,?)",
                (self.user, self.task, 35, 25, 10),
            )
            task = view(c, self.user, self.task)
            active = tasks_for(c, self.user)
        self.assertEqual(
            (task["studied_minutes"], task["credited_minutes"], task["remaining_minutes"]),
            (35, 25, 65),
        )
        self.assertEqual(active[0]["remaining_minutes"], 65)
        self.assertEqual(self.allocated(self.plan()), 65)

    def test_task_card_and_list_share_the_progress_snapshot(self):
        from app.telegram_reads import TASK_SNAPSHOT, TASKS

        self.log(25)
        with db(read_only=True) as c:
            card = c.execute(TASK_SNAPSHOT, (self.task, self.user)).fetchone()
            listing = c.execute(TASKS, (self.user, 0)).fetchone()
            actual = view(c, self.user, self.task)
        for key in ("studied_minutes", "credited_minutes", "remaining_minutes"):
            self.assertEqual(card[key], actual[key])
            self.assertEqual(listing[key], actual[key])

    def test_progress_changes_revision_without_rewriting_old_action_guard(self):
        from app.task_actions import _guard, perform, undo

        task = self.current()
        legacy = {
            key: value
            for key, value in task.items()
            if key not in ("studied_minutes", "credited_minutes", "remaining_minutes")
        }
        self.assertEqual(_guard(task), _guard(legacy))
        start = datetime.now(timezone.utc) + timedelta(hours=1)
        with db(write=True) as c:
            action = perform(
                c, self.user, self.task, "postpone", revision(c, self.user), "old-action", start
            )
        self.log(25)
        with self.assertRaises(HTTPException) as caught, db(write=True) as c:
            undo(c, self.user, action["action_id"], action["after_revision"])
        self.assertEqual(caught.exception.status_code, 409)


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class StudyProgressPlannerPostgreSQL(StudyProgressPlanner):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()

    def backend_settings(self):
        return {
            "DATABASE_URL": os.environ["KNOWLY_TEST_POSTGRES"],
            "KNOWLY_MODE": "cloud",
            "KNOWLY_NODE_ROLE": "server",
        }
