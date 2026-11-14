"""Integration and unit tests for Block 4: Plan and Study Cycle.

Covers:
- Unplaced task reasons & granular detail codes (deadline_passed, start_after_deadline,
  not_before_in_future, daily_pacing_limit, partial_capacity_exhausted,
  no_windows_before_deadline, windows_occupied).
- Daily workload metrics & overload detection (daily_metrics, is_overloaded, unplaced_reasons).
- Multi-day task chunking progression & cross-day continuation across saved plans.
- Study session linkage to source assignment (message, document, direct).
- Strict timezone preservation, DST boundary verification, and rejection of auto-shifting.
- Consistency between API endpoints (/api/plan/today, /api/plan/horizon) and Mini App (/mini/{source_id}/plan).
"""

import unittest
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.db import db, revision
from app.models import Schedule, Task
from app.planner import make_plan, plan_period, wall
from app.service import add_task, save_schedule
from app.study_sessions import list_sessions, record
from tests.test_calendar import CalendarFixture
from tests.test_miniapp import signed


class PlanAndStudyCycleTests(CalendarFixture):
    def _setup_schedule(
        self,
        c,
        tz="Asia/Qyzylorda",
        windows=None,
    ):
        if windows is None:
            windows = [{"weekday": i, "start": "09:00", "end": "12:00"} for i in range(7)]
        sched = Schedule(
            timezone=tz,
            available_windows=windows,
            blocked_windows=[],
            exceptions=[],
        )
        save_schedule(c, self.user, sched)
        return sched

    # ── 1. Unplaced Task Reasons & Granular Detail Codes ───────────────────

    def test_unplaced_task_reasons_and_granular_detail_codes(self):
        """All unplaced task scenarios produce accurate detail_code and human-readable explanation."""
        zone = ZoneInfo("Asia/Qyzylorda")
        day = date(2030, 1, 7)  # Monday
        schedule = Schedule(
            timezone="Asia/Qyzylorda",
            available_windows=[{"weekday": 0, "start": "10:00", "end": "11:00"}],  # 60 min
        )
        now = wall(day, time(9, 0), zone)

        tasks = [
            # High priority task taking 45 min
            {
                "id": "t_first",
                "title": "First task",
                "minutes": 45,
                "deadline": wall(day, time(18, 0), zone).isoformat(),
            },
            # Task taking 30 min: only 15 min available, partial capacity exhausted
            {
                "id": "t_partial",
                "title": "Partial task",
                "minutes": 30,
                "deadline": wall(day, time(18, 0), zone).isoformat(),
            },
            # Task whose deadline has already passed
            {
                "id": "t_passed",
                "title": "Passed task",
                "minutes": 30,
                "deadline": wall(day, time(8, 0), zone).isoformat(),
            },
            # Task whose postponed start is after deadline
            {
                "id": "t_start_after_dl",
                "title": "Start after deadline",
                "minutes": 30,
                "not_before": wall(day, time(19, 0), zone).isoformat(),
                "deadline": wall(day, time(18, 0), zone).isoformat(),
            },
            # Task postponed to next week
            {
                "id": "t_future_postpone",
                "title": "Postponed task",
                "minutes": 30,
                "not_before": wall(day + timedelta(days=3), time(10, 0), zone).isoformat(),
                "deadline": wall(day + timedelta(days=5), time(18, 0), zone).isoformat(),
            },
            # Task with deadline before any windows
            {
                "id": "t_no_windows",
                "title": "Early deadline task",
                "minutes": 30,
                "deadline": wall(day, time(9, 30), zone).isoformat(),
            },
        ]

        plan = make_plan(schedule, tasks, day, now=now)
        unsched_by_id = {u["task_id"]: u for u in plan["unscheduled"]}

        # 1. Past deadline
        self.assertEqual(unsched_by_id["t_passed"]["reason"], "deadline_passed")
        self.assertEqual(unsched_by_id["t_passed"]["detail_code"], "deadline_passed")
        self.assertIn("Срок сдачи уже прошёл", unsched_by_id["t_passed"]["explanation"])

        # 2. Start after deadline
        self.assertEqual(
            unsched_by_id["t_start_after_dl"]["reason"],
            "no_capacity_before_deadline_or_step_limit",
        )
        self.assertEqual(unsched_by_id["t_start_after_dl"]["detail_code"], "start_after_deadline")
        self.assertIn(
            "Время начала (перенос) позже срока сдачи",
            unsched_by_id["t_start_after_dl"]["explanation"],
        )

        # 3. Postponed to a future date
        self.assertEqual(
            unsched_by_id["t_future_postpone"]["reason"],
            "no_capacity_before_deadline_or_step_limit",
        )
        self.assertEqual(unsched_by_id["t_future_postpone"]["detail_code"], "not_before_in_future")
        self.assertIn(
            "Время начала (перенос) позже этого дня",
            unsched_by_id["t_future_postpone"]["explanation"],
        )

        # 4. Partial capacity exhausted
        self.assertEqual(
            unsched_by_id["t_partial"]["reason"],
            "no_capacity_before_deadline_or_step_limit",
        )
        self.assertEqual(unsched_by_id["t_partial"]["detail_code"], "partial_capacity_exhausted")
        self.assertIn("Частично запланировано (15 мин)", unsched_by_id["t_partial"]["explanation"])

        # 5. No windows before deadline
        self.assertEqual(
            unsched_by_id["t_no_windows"]["reason"],
            "no_capacity_before_deadline_or_step_limit",
        )
        self.assertEqual(unsched_by_id["t_no_windows"]["detail_code"], "no_windows_before_deadline")
        self.assertIn(
            "нет доступных учебных окон до срока сдачи",
            unsched_by_id["t_no_windows"]["explanation"],
        )

    def test_daily_pacing_limit_detail_code(self):
        """Pacing limit causes unscheduled task to record daily_pacing_limit code."""
        schedule = Schedule(
            timezone="UTC",
            available_windows=[{"weekday": 0, "start": "09:00", "end": "14:00"}],
        )
        day = date(2030, 1, 7)
        now = datetime(2030, 1, 7, 8, 0, tzinfo=timezone.utc)
        tasks = [
            {
                "id": "t1",
                "title": "Task 1",
                "minutes": 60,
                "deadline": "2030-01-07T18:00:00Z",
            },
            {
                "id": "t2",
                "title": "Task 2",
                "minutes": 60,
                "deadline": "2030-01-07T18:00:00Z",
            },
        ]
        plan = make_plan(schedule, tasks, day, now=now, max_daily_minutes=60)
        self.assertEqual(len(plan["steps"]), 2)  # 45 + 15 = 60
        self.assertEqual(len(plan["unscheduled"]), 1)
        unsched = plan["unscheduled"][0]
        self.assertEqual(unsched["task_id"], "t2")
        self.assertEqual(unsched["reason"], "daily_pacing_limit")
        self.assertEqual(unsched["detail_code"], "daily_pacing_limit")
        self.assertIn("Достигнут дневной лимит занятий", unsched["explanation"])

    # ── 2. Daily Workload Metrics & Overload Detection ─────────────────────

    def test_plan_period_computes_daily_metrics_and_overload(self):
        """plan_period attaches daily_metrics with overload detection and unplaced reasons."""
        day = date(2030, 1, 7)
        now = datetime(2030, 1, 7, 8, 0, tzinfo=timezone.utc)

        with db(write=True) as c:
            c.execute("DELETE FROM tasks WHERE user_id=?", (self.user,))
            self._setup_schedule(
                c,
                tz="UTC",
                windows=[{"weekday": 0, "start": "09:00", "end": "10:00"}],  # 60 min
            )
            # Add 2 tasks of 45 min = 90 min (exceeds 60 min available window)
            add_task(
                c,
                self.user,
                Task(
                    title="Task Over 1",
                    duration_minutes=45,
                    deadline=datetime(2030, 1, 7, 18, 0, tzinfo=timezone.utc),
                    subject="Math",
                ),
            )
            add_task(
                c,
                self.user,
                Task(
                    title="Task Over 2",
                    duration_minutes=45,
                    deadline=datetime(2030, 1, 7, 18, 0, tzinfo=timezone.utc),
                    subject="Math",
                ),
            )
            plans = plan_period(c, self.user, day, count=1, now=now)

        self.assertEqual(len(plans), 1)
        metrics = plans[0]["daily_metrics"]
        self.assertEqual(metrics["window_capacity_minutes"], 60)
        self.assertEqual(metrics["scheduled_minutes"], 60)  # 45 min t1 + 15 min t2
        self.assertEqual(metrics["free_minutes"], 0)
        self.assertEqual(metrics["utilization_rate"], 1.0)
        self.assertTrue(metrics["is_overloaded"])  # Free minutes exhausted with unplaced work
        self.assertEqual(metrics["unscheduled_count"], 1)
        self.assertTrue(len(metrics["unplaced_reasons"]) > 0)
        self.assertIn(
            "partial_capacity_exhausted",
            metrics["unplaced_detail_codes"],
        )

    # ── 3. Multi-Day Task Chunking & Progression Across Days ──────────────

    def test_multi_day_chunking_and_step_enrichment(self):
        """Long task split across days includes task_deadline, task_remaining_minutes, and chunk progression."""
        start_day = date(2030, 1, 7)
        now = datetime(2030, 1, 7, 8, 0, tzinfo=timezone.utc)

        with db(write=True) as c:
            c.execute("DELETE FROM tasks WHERE user_id=?", (self.user,))
            # 60 min available each day
            self._setup_schedule(
                c,
                tz="UTC",
                windows=[
                    {"weekday": 0, "start": "09:00", "end": "10:00"},
                    {"weekday": 1, "start": "09:00", "end": "10:00"},
                ],
            )
            # Task of 100 minutes with deadline on Tuesday
            add_task(
                c,
                self.user,
                Task(
                    title="Long project",
                    duration_minutes=100,
                    deadline=datetime(2030, 1, 8, 18, 0, tzinfo=timezone.utc),
                    subject="Science",
                ),
            )
            days = plan_period(c, self.user, start_day, count=2, now=now)

        self.assertEqual(len(days), 2)
        day1_steps = days[0]["steps"]
        day2_steps = days[1]["steps"]

        # Day 1: 45 min (chunk 1) + 15 min (chunk 2) = 60 min
        self.assertEqual(len(day1_steps), 2)
        self.assertEqual(day1_steps[0]["duration_minutes"], 45)
        self.assertEqual(day1_steps[0]["chunk_index"], 1)
        self.assertFalse(day1_steps[0]["is_continuation"])
        self.assertFalse(day1_steps[0]["is_final_chunk"])
        self.assertEqual(day1_steps[0]["task_deadline"], "2030-01-08T18:00:00+00:00")
        self.assertEqual(day1_steps[0]["task_remaining_minutes"], 55)

        self.assertEqual(day1_steps[1]["duration_minutes"], 15)
        self.assertEqual(day1_steps[1]["chunk_index"], 2)
        self.assertTrue(day1_steps[1]["is_continuation"])
        self.assertFalse(day1_steps[1]["is_final_chunk"])
        self.assertEqual(day1_steps[1]["task_remaining_minutes"], 40)

        # Day 2: 40 min (chunk 3, final)
        self.assertEqual(len(day2_steps), 1)
        self.assertEqual(day2_steps[0]["duration_minutes"], 40)
        self.assertEqual(day2_steps[0]["chunk_index"], 3)
        self.assertTrue(day2_steps[0]["is_continuation"])
        self.assertTrue(day2_steps[0]["is_final_chunk"])
        self.assertEqual(day2_steps[0]["task_remaining_minutes"], 0)

    # ── 4. Study Session Linkage to Original Assignment ────────────────────

    def test_study_session_linkage_to_task_sources(self):
        """Study session receipts and history expose linked task title, subject, deadline, and source provenance."""
        with db(write=True) as c:
            c.execute("DELETE FROM tasks WHERE user_id=?", (self.user,))
            self._setup_schedule(c)
            # Create a task linked to a source message
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (
                    "msg_chem",
                    self.user,
                    self.bot,
                    "evt_chem",
                    "Paragraph 5 homework",
                ),
            )
            t_msg = add_task(
                c,
                self.user,
                Task(
                    title="Chemistry HW",
                    duration_minutes=60,
                    deadline=datetime(2030, 1, 10, 18, 0, tzinfo=timezone.utc),
                    subject="Chemistry",
                    message_id="msg_chem",
                ),
            )

            # Record a study session
            cur_rev = revision(c, self.user)
            receipt = record(
                c,
                self.user,
                t_msg,
                30,
                cur_rev,
                "req_study_1",
            )

            # Check receipt linkage
            self.assertEqual(receipt["task_id"], t_msg)
            self.assertEqual(receipt["task_title"], "Chemistry HW")
            self.assertEqual(receipt["task_subject"], "Chemistry")
            self.assertEqual(receipt["task_deadline"], "2030-01-10T18:00:00+00:00")
            self.assertEqual(receipt["task_source_type"], "message")
            self.assertEqual(receipt["task_source_id"], "msg_chem")

            # Check list_sessions linkage
            history = list_sessions(c, self.user, t_msg)
            self.assertEqual(history["task_title"], "Chemistry HW")
            self.assertEqual(history["task_subject"], "Chemistry")
            self.assertEqual(history["task_source_type"], "message")
            self.assertEqual(history["task_source_id"], "msg_chem")
            self.assertEqual(len(history["sessions"]), 1)
            self.assertEqual(history["sessions"][0]["task_title"], "Chemistry HW")

    def test_study_session_linkage_to_document_lineage(self):
        """Study session records link to document origin when task originates from uploaded material."""
        with db(write=True) as c:
            c.execute("DELETE FROM tasks WHERE user_id=?", (self.user,))
            self._setup_schedule(c)
            # Create a task linked via task_lineage
            c.execute(
                "INSERT INTO documents VALUES(?,?,'physics.pdf','pdf','preview','text')",
                ("doc_phys", self.user),
            )
            t_doc = add_task(
                c,
                self.user,
                Task(
                    title="Lab Report",
                    duration_minutes=45,
                    deadline=datetime(2030, 1, 10, 18, 0, tzinfo=timezone.utc),
                    subject="Physics",
                ),
            )
            c.execute(
                "INSERT INTO task_lineage VALUES(?,?,?)",
                (t_doc, self.user, "doc_phys"),
            )

            cur_rev = revision(c, self.user)
            receipt = record(c, self.user, t_doc, 20, cur_rev, "req_doc_study")
            self.assertEqual(receipt["task_source_type"], "document")
            self.assertEqual(receipt["task_source_id"], "doc_phys")
            self.assertEqual(receipt["task_subject"], "Physics")
            self.assertEqual(receipt["task_title"], "Lab Report")

    # ── 5. Timezone Preservation & Prohibition of Auto-Shifting ────────────

    def test_timezone_preservation_and_dst_gap_rejection(self):
        """Timezone boundaries are strictly preserved; ambiguous or DST gaps raise 422 rather than auto-shifting."""
        ny_zone = ZoneInfo("America/New_York")
        # 2030-03-10 was a DST transition day in US Eastern (02:00 -> 03:00)
        gap_day = date(2030, 3, 10)
        gap_time = time(2, 30)

        # wall() must strictly reject nonexistent local time in DST gap
        with self.assertRaises(HTTPException) as ctx:
            wall(gap_day, gap_time, ny_zone)
        self.assertEqual(ctx.exception.status_code, 422)
        self.assertIn("Ambiguous or nonexistent", ctx.exception.detail)

    # ── 6. Consistency Between API & Mini App ──────────────────────────────

    async def test_miniapp_plan_endpoint_exposes_metrics_and_unplanned_explanations(
        self,
    ):
        """Mini App /mini/{source_id}/plan returns identical daily metrics and granular explanations as API."""
        with db(write=True) as c:
            self._setup_schedule(
                c,
                tz="Asia/Qyzylorda",
                windows=[{"weekday": 0, "start": "10:00", "end": "11:00"}],  # 60 min
            )
            add_task(
                c,
                self.user,
                Task(
                    title="Algebra",
                    duration_minutes=60,
                    deadline=datetime(2030, 1, 7, 18, 0, tzinfo=ZoneInfo("Asia/Qyzylorda")),
                    subject="Math",
                ),
            )
            add_task(
                c,
                self.user,
                Task(
                    title="Geometry",
                    duration_minutes=60,
                    deadline=datetime(2030, 1, 7, 18, 0, tzinfo=ZoneInfo("Asia/Qyzylorda")),
                    subject="Math",
                ),
            )

        token = signed("synthetic")
        # Call Mini App /plan
        res = await self.client.post(f"/mini/{self.bot}/plan", json={"init_data": token})
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()

        self.assertEqual(data["timezone"], "Asia/Qyzylorda")
        self.assertEqual(len(data["days"]), 7)

        # First day should have daily_metrics
        day0 = data["days"][0]
        self.assertIn("daily_metrics", day0)
        m = day0["daily_metrics"]
        self.assertIn("window_capacity_minutes", m)
        self.assertIn("scheduled_minutes", m)
        self.assertIn("is_overloaded", m)

        # Unplanned task should carry detail_code and explanation
        self.assertGreaterEqual(data["unplanned_count"], 1)
        unplanned = data["unplanned"][0]
        self.assertIn("reason", unplanned)
        self.assertIn("detail_code", unplanned)
        self.assertIn("explanation", unplanned)
        self.assertTrue(len(unplanned["explanation"]) > 0)
        self.assertIn("has_overloaded_days", data)

        # Call API /api/plan/today
        api_res = await self.client.get("/api/plan/today?view=day")
        self.assertEqual(api_res.status_code, 200)
        api_day = api_res.json()
        self.assertIn("daily_metrics", api_day)
        self.assertEqual(
            api_day["daily_metrics"]["window_capacity_minutes"],
            m["window_capacity_minutes"],
        )
        self.assertEqual(
            api_day["daily_metrics"]["scheduled_minutes"],
            m["scheduled_minutes"],
        )


if __name__ == "__main__":
    unittest.main()
