"""Comprehensive tests for the multi-day planning horizon, task chunking,

cross-day allocation tracking, daily pacing limits, and deadline alerts.
"""

import hashlib
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.db import db
from app.main import app
from app.models import Schedule, Task
from app.planner import (
    HORIZON_INTERPRETATION,
    make_plan,
    plan_horizon,
    plan_period,
    step_minutes,
)
from app.service import add_task, save_schedule


class MultiDayPlannerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = str(uuid4())
        self.other = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            for u in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (u, hashlib.sha256(u.encode()).hexdigest()),
                )
                c.execute(
                    "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                    (u, "cloud", "adult", "KZ"),
                )

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(self.user, 1)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )
        self.other_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(self.other, 1)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.other},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.other_client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    def _setup_schedule(self, user, timezone="UTC", daily_start="09:00", daily_end="13:00"):
        windows = [{"weekday": i, "start": daily_start, "end": daily_end} for i in range(7)]
        sched = Schedule(
            timezone=timezone,
            available_windows=windows,
            blocked_windows=[],
            exceptions=[],
        )
        with db(write=True) as c:
            save_schedule(c, user, sched)
        return sched

    # ── Test 1: Task chunking & sequence metadata ──────────────────────

    def test_task_chunking_and_metadata_progression(self):
        """A 110-minute task is sliced into 45+45+20 min chunks with proper metadata."""
        schedule = Schedule(
            timezone="UTC",
            available_windows=[{"weekday": 0, "start": "09:00", "end": "12:00"}],
        )
        day = date(2030, 1, 7)  # Monday
        now = datetime(2030, 1, 7, 8, 0, tzinfo=timezone.utc)
        tasks = [
            {
                "id": "t_long",
                "title": "Quantum Mechanics",
                "subject": "Physics",
                "minutes": 110,
                "deadline": "2030-01-07T18:00:00Z",
            }
        ]

        plan = make_plan(schedule, tasks, day, now=now)
        steps = plan["steps"]
        self.assertEqual(len(steps), 3)
        self.assertEqual([s["duration_minutes"] for s in steps], [45, 45, 20])

        # Chunk 1
        self.assertEqual(steps[0]["chunk_index"], 1)
        self.assertEqual(steps[0]["total_chunks_estimated"], 3)
        self.assertFalse(steps[0]["is_continuation"])
        self.assertFalse(steps[0]["is_final_chunk"])

        # Chunk 2
        self.assertEqual(steps[1]["chunk_index"], 2)
        self.assertEqual(steps[1]["total_chunks_estimated"], 3)
        self.assertTrue(steps[1]["is_continuation"])
        self.assertFalse(steps[1]["is_final_chunk"])

        # Chunk 3
        self.assertEqual(steps[2]["chunk_index"], 3)
        self.assertEqual(steps[2]["total_chunks_estimated"], 3)
        self.assertTrue(steps[2]["is_continuation"])
        self.assertTrue(steps[2]["is_final_chunk"])

    # ── Test 2: Daily pacing cap and spillover ──────────────────────────

    def test_daily_pacing_limit_causes_graceful_spillover(self):
        """When max_daily_minutes is set, study time is capped and excess spills over."""
        schedule = Schedule(
            timezone="UTC",
            available_windows=[
                {"weekday": 0, "start": "09:00", "end": "18:00"},
                {"weekday": 1, "start": "09:00", "end": "18:00"},
            ],
        )
        day1 = date(2030, 1, 7)  # Monday
        day2 = date(2030, 1, 8)  # Tuesday
        now = datetime(2030, 1, 7, 8, 0, tzinfo=timezone.utc)

        tasks = [
            {
                "id": "t_heavy",
                "title": "Full Syllabus Review",
                "subject": "Math",
                "minutes": 150,
                "deadline": "2030-01-10T18:00:00Z",
            }
        ]

        # Day 1 with max_daily_minutes = 90 (two 45-min sessions)
        plan1 = make_plan(schedule, tasks, day1, now=now, max_daily_minutes=90)
        self.assertEqual(sum(s["duration_minutes"] for s in plan1["steps"]), 90)
        self.assertEqual(len(plan1["steps"]), 2)
        self.assertTrue(any(u["reason"] == "daily_pacing_limit" for u in plan1["unscheduled"]))

        # Day 2 resumes with remaining 60 minutes
        reserved = step_minutes(plan1["steps"])
        self.assertEqual(reserved, {"t_heavy": 90})

        plan2 = make_plan(schedule, tasks, day2, now=now, reserved=reserved, max_daily_minutes=90)
        self.assertEqual(sum(s["duration_minutes"] for s in plan2["steps"]), 60)
        self.assertEqual(len(plan2["steps"]), 2)  # 45 + 15 min
        self.assertEqual(plan2["unscheduled"], [])

    # ── Test 3: Plan period multi-day cascading with pacing ─────────────

    async def test_plan_period_cascades_and_tracks_chunks_across_days(self):
        """plan_period distributes tasks across days and maintains sequential chunk numbers."""
        self._setup_schedule(self.user, daily_start="09:00", daily_end="11:00")  # 120 min/day
        start_day = date(2030, 1, 7)
        now = datetime(2030, 1, 7, 8, 0, tzinfo=timezone.utc)

        with db(write=True) as c:
            add_task(
                c,
                self.user,
                Task(
                    title="Deep Learning",
                    duration_minutes=200,
                    deadline="2030-01-12T18:00:00Z",
                    subject="AI",
                ),
            )
            # Run 3-day period with 90 min daily pacing
            days = plan_period(
                c,
                self.user,
                start_day,
                count=3,
                now=now,
                max_daily_minutes=90,
            )

        self.assertEqual(len(days), 3)

        # Day 1: 90 min scheduled (45 + 45), 110 remaining
        d1_steps = days[0]["steps"]
        self.assertEqual(sum(s["duration_minutes"] for s in d1_steps), 90)
        self.assertEqual(d1_steps[0]["chunk_index"], 1)
        self.assertEqual(d1_steps[1]["chunk_index"], 2)

        # Day 2: 90 min scheduled (45 + 45), 20 remaining
        d2_steps = days[1]["steps"]
        self.assertEqual(sum(s["duration_minutes"] for s in d2_steps), 90)
        self.assertEqual(d2_steps[0]["chunk_index"], 3)
        self.assertEqual(d2_steps[1]["chunk_index"], 4)

        # Day 3: final 20 min scheduled
        d3_steps = days[2]["steps"]
        self.assertEqual(sum(s["duration_minutes"] for s in d3_steps), 20)
        self.assertEqual(d3_steps[0]["chunk_index"], 5)
        self.assertTrue(d3_steps[0]["is_final_chunk"])

    # ── Test 4: Plan horizon full projection and task allocations ───────

    async def test_plan_horizon_cross_day_task_allocations_and_metrics(self):
        """plan_horizon computes structured allocations, metrics, and pacing flags."""
        self._setup_schedule(self.user, daily_start="10:00", daily_end="14:00")  # 240 min/day
        start_day = date(2030, 2, 4)  # Monday
        now = datetime(2030, 2, 4, 9, 0, tzinfo=timezone.utc)

        with db(write=True) as c:
            t1 = add_task(
                c,
                self.user,
                Task(
                    title="Chemistry Lab",
                    duration_minutes=90,
                    deadline="2030-02-05T18:00:00Z",
                    subject="Chemistry",
                ),
            )
            t2 = add_task(
                c,
                self.user,
                Task(
                    title="Calculus Exam Prep",
                    duration_minutes=150,
                    deadline="2030-02-08T18:00:00Z",
                    subject="Math",
                ),
            )

            result = plan_horizon(
                c,
                self.user,
                start_date=start_day,
                days=5,
                max_daily_minutes=120,
                now=now,
            )

        metrics = result["horizon_metrics"]
        self.assertEqual(metrics["horizon_days"], 5)
        self.assertEqual(metrics["start_date"], "2030-02-04")
        self.assertEqual(metrics["end_date"], "2030-02-08")
        self.assertEqual(metrics["total_study_minutes"], 240)  # 90 + 150 = 240
        self.assertEqual(metrics["tasks_fully_scheduled"], 2)
        self.assertEqual(metrics["tasks_unscheduled"], 0)
        self.assertEqual(result["interpretation"], HORIZON_INTERPRETATION)

        # Check allocations
        alloc_map = {a["task_id"]: a for a in result["task_allocations"]}
        self.assertIn(t1, alloc_map)
        self.assertIn(t2, alloc_map)

        self.assertEqual(alloc_map[t1]["allocated_minutes"], 90)
        self.assertTrue(alloc_map[t1]["completed_in_horizon"])
        self.assertEqual(alloc_map[t1]["remaining_unscheduled"], 0)

        self.assertEqual(alloc_map[t2]["allocated_minutes"], 150)
        self.assertTrue(alloc_map[t2]["completed_in_horizon"])
        self.assertEqual(alloc_map[t2]["remaining_unscheduled"], 0)

    # ── Test 5: Deadline alerts on capacity deficit ─────────────────────

    async def test_deadline_alerts_on_insufficient_capacity(self):
        """When capacity before deadline is insufficient, a deadline alert is generated."""
        # Only 60 min of windows on Monday, deadline Monday evening
        schedule = Schedule(
            timezone="UTC",
            available_windows=[{"weekday": 0, "start": "09:00", "end": "10:00"}],
        )
        with db(write=True) as c:
            save_schedule(c, self.user, schedule)
            add_task(
                c,
                self.user,
                Task(
                    title="Urgent Thesis",
                    duration_minutes=120,
                    deadline="2030-02-04T18:00:00Z",
                    subject="Academic",
                ),
            )
            result = plan_horizon(
                c,
                self.user,
                start_date=date(2030, 2, 4),
                days=3,
                now=datetime(2030, 2, 4, 8, 0, tzinfo=timezone.utc),
            )

        alerts = result["deadline_alerts"]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["title"], "Urgent Thesis")
        self.assertEqual(alerts[0]["deficit_minutes"], 60)
        self.assertEqual(alerts[0]["reason"], "deadline_capacity_deficit")
        self.assertIn("не хватает 60 мин", alerts[0]["explanation"])

    # ── Test 6: Parameter validation ───────────────────────────────────

    async def test_parameter_validation_boundaries(self):
        """Days outside 1-30 or max_daily_minutes outside 30-720 raise 422."""
        self._setup_schedule(self.user)
        with db(write=True) as c:
            with self.assertRaises(HTTPException) as cm:
                plan_horizon(c, self.user, days=0)
            self.assertEqual(cm.exception.status_code, 422)

            with self.assertRaises(HTTPException) as cm:
                plan_horizon(c, self.user, days=31)
            self.assertEqual(cm.exception.status_code, 422)

            with self.assertRaises(HTTPException) as cm:
                plan_horizon(c, self.user, days=7, max_daily_minutes=20)
            self.assertEqual(cm.exception.status_code, 422)

            with self.assertRaises(HTTPException) as cm:
                plan_horizon(c, self.user, days=7, max_daily_minutes=800)
            self.assertEqual(cm.exception.status_code, 422)

            with self.assertRaises(HTTPException) as cm:
                plan_horizon(c, self.user, start_date="bad-date")
            self.assertEqual(cm.exception.status_code, 422)

    # ── Test 7: HTTP API endpoint and Cache-Control ─────────────────────

    async def test_plan_horizon_http_endpoint_and_cache_control(self):
        """GET /api/plan/horizon returns 200 with private, no-store."""
        self._setup_schedule(self.user)
        with db(write=True) as c:
            add_task(
                c,
                self.user,
                Task(title="Bio", duration_minutes=60, deadline="2030-03-01T18:00:00Z"),
            )

        resp = await self.client.get("/api/plan/horizon?days=5&max_daily_minutes=120")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("cache-control"), "private, no-store")
        data = resp.json()

        self.assertIn("horizon_metrics", data)
        self.assertIn("task_allocations", data)
        self.assertIn("deadline_alerts", data)
        self.assertEqual(data["horizon_metrics"]["horizon_days"], 5)
        self.assertEqual(data["interpretation"], "multi_day_capacity_balanced_heuristic")

    # ── Test 8: HTTP API flexible days on /api/plan/today ───────────────

    async def test_plan_today_view_week_with_custom_days(self):
        """GET /api/plan/today?view=week&days=10 returns 10 days."""
        self._setup_schedule(self.user)
        resp = await self.client.get("/api/plan/today?view=week&days=10")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["days"]), 10)

    # ── Test 9: Multi-user isolation ───────────────────────────────────

    async def test_multi_user_horizon_isolation(self):
        """User A's horizon plan does not include User B's tasks or schedule."""
        self._setup_schedule(self.user)
        self._setup_schedule(self.other)

        with db(write=True) as c:
            add_task(
                c,
                self.user,
                Task(
                    title="User A Secret Task", duration_minutes=45, deadline="2030-03-01T18:00:00Z"
                ),
            )
            add_task(
                c,
                self.other,
                Task(title="User B Task", duration_minutes=45, deadline="2030-03-01T18:00:00Z"),
            )

        resp_a = await self.client.get("/api/plan/horizon?days=3")
        self.assertEqual(resp_a.status_code, 200)
        titles_a = [a["title"] for a in resp_a.json()["task_allocations"]]
        self.assertIn("User A Secret Task", titles_a)
        self.assertNotIn("User B Task", titles_a)

        resp_b = await self.other_client.get("/api/plan/horizon?days=3")
        self.assertEqual(resp_b.status_code, 200)
        titles_b = [a["title"] for a in resp_b.json()["task_allocations"]]
        self.assertIn("User B Task", titles_b)
        self.assertNotIn("User A Secret Task", titles_b)


if __name__ == "__main__":
    unittest.main()
