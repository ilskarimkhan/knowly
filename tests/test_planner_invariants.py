"""Planner guarantees under fragmented capacity, saved history and DST changes."""

import hashlib
import json
import os
import random
import tempfile
import unittest
from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.db import db
from app.models import Schedule
from app.planner import make_plan, plan_horizon, plan_period, step_minutes, wall


def task(ident, minutes, deadline, **extra):
    return {"id": ident, "title": ident, "minutes": minutes, "deadline": deadline, **extra}


class PlannerInvariants(unittest.TestCase):
    def test_overlapping_busy_windows_are_subtracted_without_duplicate_capacity(self):
        day = date(2030, 1, 7)
        schedule = Schedule(
            timezone="UTC",
            available_windows=[{"weekday": 0, "start": "09:00", "end": "12:00"}],
            blocked_windows=[
                {"weekday": 0, "start": "09:30", "end": "10:30"},
                {"weekday": 0, "start": "10:00", "end": "11:00"},
            ],
            exceptions=[{"date": day, "start": "10:45", "end": "11:15"}],
        )
        now = datetime(2030, 1, 7, 8, tzinfo=timezone.utc)
        plan = make_plan(
            schedule,
            [task("test", 90, "2030-01-07T12:00:00Z")],
            day,
            now=now,
            occupied=[(now + timedelta(hours=3), now + timedelta(hours=3, minutes=30))],
        )
        self.assertEqual(step_minutes(plan["steps"]), {"test": 60})
        self.assertEqual(plan["unscheduled"][0]["remaining_minutes"], 30)
        self.assertEqual(
            [s["start"] for s in plan["steps"]],
            ["2030-01-07T09:00:00+00:00", "2030-01-07T11:30:00+00:00"],
        )

    def test_exam_weight_cannot_make_a_feasible_earlier_deadline_fail(self):
        day = date(2030, 1, 7)
        schedule = Schedule(
            timezone="UTC", available_windows=[{"weekday": 0, "start": "09:00", "end": "11:00"}]
        )
        tasks = [
            task("ordinary", 30, "2030-01-07T09:30:00Z"),
            task("exam", 90, "2030-01-07T11:00:00Z", exam_weight=1),
        ]
        plan = make_plan(schedule, tasks, day, now=datetime(2030, 1, 7, 9, tzinfo=timezone.utc))
        self.assertEqual(plan["unscheduled"], [])
        self.assertEqual(step_minutes(plan["steps"]), {"ordinary": 30, "exam": 90})
        self.assertEqual(plan["steps"][0]["task_id"], "ordinary")

    def test_equal_deadlines_use_exam_preference_then_stable_id(self):
        day = date(2030, 1, 7)
        schedule = Schedule(
            timezone="UTC", available_windows=[{"weekday": 0, "start": "09:00", "end": "10:00"}]
        )
        due = "2030-01-07T10:00:00Z"
        tasks = [task("z", 20, due), task("b", 20, due, exam_weight=1), task("a", 20, due)]
        now = datetime(2030, 1, 7, 8, tzinfo=timezone.utc)
        first = make_plan(schedule, tasks, day, now=now)
        second = make_plan(schedule, list(reversed(tasks)), day, now=now)
        self.assertEqual(first, second)
        self.assertEqual([step["task_id"] for step in first["steps"]], ["b", "a", "z"])

    def test_dst_gaps_and_repeated_endpoints_require_clarification(self):
        zone = ZoneInfo("America/New_York")
        for day, clock in ((date(2030, 3, 10), time(2, 30)), (date(2030, 11, 3), time(1, 30))):
            with self.subTest(day=day), self.assertRaises(HTTPException) as error:
                wall(day, clock, zone)
            self.assertEqual(error.exception.status_code, 422)

    def test_crossing_dst_uses_elapsed_minutes_and_does_not_overlap(self):
        for day, start, end, expected in (
            (date(2030, 3, 10), "01:00", "04:00", 120),
            (date(2030, 11, 3), "00:00", "03:00", 240),
        ):
            with self.subTest(day=day):
                schedule = Schedule(
                    timezone="America/New_York",
                    available_windows=[{"weekday": 6, "start": start, "end": end}],
                )
                now = datetime.combine(day, time(), timezone.utc)
                plan = make_plan(
                    schedule,
                    [task("dst", expected, (now + timedelta(days=1)).isoformat())],
                    day,
                    now=now,
                )
                self.assertEqual(step_minutes(plan["steps"]), {"dst": expected})
                self.assertEqual(plan["unscheduled"], [])
                for a, b in zip(plan["steps"], plan["steps"][1:], strict=False):
                    self.assertLessEqual(
                        datetime.fromisoformat(a["end"]), datetime.fromisoformat(b["start"])
                    )

    def test_multizone_deadlines_and_unscheduled_explanations(self):
        day = date(2030, 1, 7)
        schedule = Schedule(
            timezone="Asia/Qyzylorda",
            available_windows=[{"weekday": 0, "start": "09:00", "end": "11:00"}],
        )
        now = datetime(2030, 1, 7, 4, 0, tzinfo=timezone.utc)
        tasks = [
            task("task_kz", 60, "2030-01-07T18:00:00+05:00", title="Казахский дедлайн"),
            task("task_ny", 60, "2030-01-07T08:00:00-05:00", title="Нью-Йорк дедлайн"),
            task("task_passed", 30, "2030-01-07T03:00:00Z", title="Просроченная задача"),
            task("task_overflow", 120, "2030-01-07T15:00:00Z", title="Длинная задача"),
        ]
        plan = make_plan(schedule, tasks, day, now=now)
        unscheduled_dict = {u["task_id"]: u for u in plan["unscheduled"]}
        self.assertIn("task_passed", unscheduled_dict)
        self.assertEqual(unscheduled_dict["task_passed"]["reason"], "deadline_passed")
        self.assertIn("Срок сдачи уже прошёл", unscheduled_dict["task_passed"]["explanation"])
        self.assertEqual(unscheduled_dict["task_passed"]["title"], "Просроченная задача")
        self.assertIn("task_overflow", unscheduled_dict)
        self.assertEqual(
            unscheduled_dict["task_overflow"]["reason"], "no_capacity_before_deadline_or_step_limit"
        )
        self.assertIn(
            "нет доступных учебных окон", unscheduled_dict["task_overflow"]["explanation"]
        )
        self.assertEqual(len(plan["steps"]), 4)
        self.assertEqual(sum(s["duration_minutes"] for s in plan["steps"]), 120)

    def test_random_fragmented_windows_conserve_duration_and_respect_bounds(self):
        rng = random.Random(382941)
        day = date(2030, 1, 7)
        midnight = datetime.combine(day, time(), timezone.utc)
        for case in range(180):
            with self.subTest(case=case):
                occupied = [(midnight + timedelta(minutes=720), midnight + timedelta(minutes=750))]
                schedule = Schedule(
                    timezone="UTC",
                    available_windows=[{"weekday": 0, "start": "08:00", "end": "18:00"}],
                    blocked_windows=[{"weekday": 0, "start": "10:30", "end": "11:15"}],
                    exceptions=[{"date": day, "start": "14:00", "end": "14:30"}],
                )
                now = midnight + timedelta(
                    minutes=rng.randrange(430, 670), seconds=rng.randrange(60)
                )
                tasks = [
                    task(
                        str(i),
                        rng.randrange(5, 240),
                        (midnight + timedelta(minutes=rng.randrange(540, 1260))).isoformat(),
                        not_before=(
                            midnight + timedelta(minutes=rng.randrange(420, 1000))
                        ).isoformat(),
                        exam_weight=rng.random(),
                    )
                    for i in range(rng.randrange(1, 10))
                ]
                reserved = {t["id"]: rng.randrange(t["minutes"] + 1) for t in tasks}
                plan = make_plan(
                    schedule, tasks, day, now=now, reserved=reserved, occupied=occupied
                )
                index = {t["id"]: t for t in tasks}
                totals = step_minutes(plan["steps"])
                for step in plan["steps"]:
                    start, end = map(datetime.fromisoformat, (step["start"], step["end"]))
                    original = index[step["task_id"]]
                    self.assertGreaterEqual(
                        start, max(now, datetime.fromisoformat(original["not_before"]))
                    )
                    self.assertLessEqual(end, datetime.fromisoformat(original["deadline"]))
                    self.assertEqual((end - start).total_seconds(), step["duration_minutes"] * 60)
                    self.assertTrue(0 < step["duration_minutes"] <= 45)
                    self.assertTrue(
                        midnight + timedelta(hours=8)
                        <= start
                        < end
                        <= midnight + timedelta(hours=18)
                    )
                    for left, right in occupied + [
                        (
                            midnight + timedelta(hours=10, minutes=30),
                            midnight + timedelta(hours=11, minutes=15),
                        ),
                        (
                            midnight + timedelta(hours=14),
                            midnight + timedelta(hours=14, minutes=30),
                        ),
                    ]:
                        self.assertTrue(end <= left or start >= right)
                for a, b in zip(plan["steps"], plan["steps"][1:], strict=False):
                    self.assertLessEqual(
                        datetime.fromisoformat(a["end"]), datetime.fromisoformat(b["start"])
                    )
                outstanding = {
                    item["task_id"]: item["remaining_minutes"] for item in plan["unscheduled"]
                }
                for original in tasks:
                    ident = original["id"]
                    self.assertEqual(
                        totals.get(ident, 0) + outstanding.get(ident, 0) + reserved[ident],
                        original["minutes"],
                    )


class SavedPlanProjection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "local",
            },
            clear=True,
        )
        self.env.start()
        self.user = str(uuid4())
        self.today = date(2030, 1, 7)
        self.schedule = Schedule(
            timezone="UTC",
            available_windows=[{"weekday": d, "start": "09:00", "end": "12:00"} for d in range(7)],
        )
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute("INSERT INTO user_state VALUES(?,0)", (self.user,))
            c.execute(
                "INSERT INTO schedules VALUES(?,?,?)",
                (
                    self.user,
                    "UTC",
                    json.dumps(self.schedule.model_dump(mode="json")["available_windows"]),
                ),
            )

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def add_task(self, ident, minutes):
        with db(write=True) as c:
            c.execute(
                "INSERT INTO tasks VALUES(?,?,NULL,?,?,?)",
                (ident, self.user, ident, minutes, "2030-01-08T12:00:00Z"),
            )
            c.execute(
                "INSERT INTO task_details VALUES(?,?,?,?,?,?,NULL)",
                (ident, self.user, "scheduled", "General", 0, 1),
            )

    def save(self, day, intervals):
        plan = {
            "engine_version": 2,
            "plan_date": day.isoformat(),
            "timezone": "UTC",
            "steps": [
                {
                    "task_id": ident,
                    "title": ident,
                    "start": f"{day}T{start}:00+00:00",
                    "end": f"{day}T{end}:00+00:00",
                    "step_order": index,
                    "duration_minutes": minutes,
                }
                for index, (ident, start, end, minutes) in enumerate(intervals, 1)
            ],
            "unscheduled": [],
        }
        content = json.dumps(plan)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO plans VALUES(?,?,?,?,?,?)",
                (str(uuid4()), self.user, day.isoformat(), 1, 0, content),
            )
        return content

    def test_locked_snapshot_produces_same_plan_as_fresh_reads(self):
        from app.db import revision
        from app.planner import load_schedule, tasks_for

        self.add_task("first", 30)
        self.add_task("second", 60)
        self.save(self.today + timedelta(days=1), [("second", "09:00", "09:30", 30)])
        now = datetime(2030, 1, 7, 8, tzinfo=timezone.utc)
        with db(write=True) as c:
            locked = (revision(c, self.user), load_schedule(c, self.user), tasks_for(c, self.user))
            fresh = plan_period(c, self.user, self.today, count=2, now=now)
            reused = plan_period(
                c, self.user, self.today, count=2, now=now, _locked_snapshot=locked
            )
        self.assertEqual(reused, fresh)

    def test_daily_pacing_counts_retained_sessions_and_spills_to_next_day(self):
        self.add_task("a_saved", 45)
        self.add_task("b_new", 60)
        history = self.save(self.today, [("a_saved", "09:00", "09:45", 45)])
        with db(write=True) as c:
            result = plan_horizon(
                c,
                self.user,
                start_date=self.today,
                days=2,
                max_daily_minutes=60,
                now=datetime(2030, 1, 7, 8, tzinfo=timezone.utc),
            )
            stored = c.execute(
                "SELECT content FROM plans WHERE user_id=? AND plan_date=?",
                (self.user, self.today.isoformat()),
            ).fetchone()["content"]
        first, second = result["days"]
        self.assertEqual(stored, history)
        self.assertEqual(step_minutes(first["steps"]), {"a_saved": 45, "b_new": 15})
        self.assertEqual(step_minutes(second["steps"]), {"b_new": 45})
        self.assertEqual(first["daily_metrics"]["scheduled_minutes"], 60)
        self.assertTrue(first["daily_metrics"]["pacing_limited"])
        self.assertFalse(first["daily_metrics"]["pacing_over_limit"])
        self.assertEqual(first["unscheduled"][0]["reason"], "daily_pacing_limit")
        self.assertIn("60 мин", first["unscheduled"][0]["explanation"])

    def test_over_limit_existing_plan_is_preserved_without_adding_more(self):
        self.add_task("a_saved", 90)
        self.add_task("b_new", 60)
        history = self.save(
            self.today,
            [
                ("a_saved", "09:00", "09:45", 45),
                ("a_saved", "09:45", "10:30", 45),
            ],
        )
        with db(write=True) as c:
            result = plan_horizon(
                c,
                self.user,
                start_date=self.today,
                days=2,
                max_daily_minutes=60,
                now=datetime(2030, 1, 7, 8, tzinfo=timezone.utc),
            )
            stored = c.execute(
                "SELECT content FROM plans WHERE user_id=? AND plan_date=?",
                (self.user, self.today.isoformat()),
            ).fetchone()["content"]
        first, second = result["days"]
        self.assertEqual(stored, history)
        self.assertEqual(step_minutes(first["steps"]), {"a_saved": 90})
        self.assertEqual(step_minutes(second["steps"]), {"b_new": 60})
        self.assertTrue(first["daily_metrics"]["pacing_over_limit"])
        self.assertEqual(first["unscheduled"][0]["reason"], "daily_pacing_limit")

    def test_capacity_metrics_clip_overlapping_calendar_and_schedule_blocks(self):
        self.add_task("task", 30)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO schedule_details VALUES(?,?,?)",
                (
                    self.user,
                    json.dumps(
                        [
                            {"weekday": 0, "start": "09:30", "end": "10:30"},
                            {"weekday": 0, "start": "10:00", "end": "11:00"},
                        ]
                    ),
                    json.dumps([{"date": str(self.today), "start": "10:45", "end": "11:15"}]),
                ),
            )
            c.execute(
                "INSERT INTO calendar_sources VALUES(?,?,?,?,?,?,?)",
                ("cal", self.user, "Calendar", "UTC", 0, 1, 0),
            )
            c.execute(
                "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                (
                    "event",
                    self.user,
                    "cal",
                    datetime(2030, 1, 7, 11, tzinfo=timezone.utc).timestamp(),
                    datetime(2030, 1, 7, 11, 30, tzinfo=timezone.utc).timestamp(),
                    "Busy",
                    "hash",
                ),
            )
            result = plan_horizon(
                c,
                self.user,
                start_date=self.today,
                days=1,
                now=datetime(2030, 1, 7, 8, tzinfo=timezone.utc),
            )
        metrics = result["days"][0]["daily_metrics"]
        self.assertEqual(metrics["window_capacity_minutes"], 60)
        self.assertEqual(metrics["scheduled_minutes"], 30)
        self.assertEqual(metrics["free_minutes"], 30)
        self.assertEqual(metrics["utilization_rate"], 0.5)

    def test_today_capacity_excludes_elapsed_time_and_clips_ongoing_step(self):
        self.add_task("ongoing", 30)
        self.save(self.today, [("ongoing", "09:00", "09:30", 30)])
        with db(write=True) as c:
            c.execute(
                "INSERT INTO calendar_sources VALUES(?,?,?,?,?,?,?)",
                ("cal", self.user, "Calendar", "UTC", 0, 1, 0),
            )
            c.execute(
                "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                (
                    "event",
                    self.user,
                    "cal",
                    datetime(2030, 1, 7, 11, tzinfo=timezone.utc).timestamp(),
                    datetime(2030, 1, 7, 11, 30, tzinfo=timezone.utc).timestamp(),
                    "Busy",
                    "hash",
                ),
            )
            result = plan_horizon(
                c,
                self.user,
                start_date=self.today,
                days=1,
                now=datetime(2030, 1, 7, 9, 15, tzinfo=timezone.utc),
            )
        metrics = result["days"][0]["daily_metrics"]
        self.assertEqual(metrics["window_capacity_minutes"], 135)
        self.assertEqual(metrics["scheduled_minutes"], 30)
        self.assertEqual(metrics["free_minutes"], 120)
        self.assertEqual(metrics["utilization_rate"], round(15 / 135, 4))

    def test_horizon_capacity_uses_calendar_instants_in_user_timezone(self):
        self.add_task("local_task", 30)
        with db(write=True) as c:
            c.execute(
                "UPDATE schedules SET timezone=? WHERE user_id=?", ("Asia/Qyzylorda", self.user)
            )
            c.execute(
                "INSERT INTO calendar_sources VALUES(?,?,?,?,?,?,?)",
                ("cal", self.user, "Calendar", "Asia/Qyzylorda", 0, 1, 0),
            )
            c.execute(
                "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                (
                    "event",
                    self.user,
                    "cal",
                    datetime(2030, 1, 7, 4, 30, tzinfo=timezone.utc).timestamp(),
                    datetime(2030, 1, 7, 5, 30, tzinfo=timezone.utc).timestamp(),
                    "Busy",
                    "hash",
                ),
            )
            result = plan_horizon(
                c,
                self.user,
                start_date=self.today,
                days=1,
                now=datetime(2030, 1, 7, 3, 30, tzinfo=timezone.utc),
            )
        day = result["days"][0]
        self.assertEqual(day["steps"][0]["start"], "2030-01-07T04:00:00+00:00")
        self.assertEqual(day["daily_metrics"]["window_capacity_minutes"], 120)
        self.assertEqual(day["daily_metrics"]["free_minutes"], 90)

    def test_ended_saved_sessions_refill_free_capacity_without_overwriting_history(self):
        for ident in ("ended", "ongoing", "later"):
            self.add_task(ident, 30)
        self.add_task("tomorrow", 60)
        historical = self.save(
            self.today,
            [
                ("ended", "09:00", "09:30", 30),
                ("ongoing", "10:00", "10:30", 30),
                ("later", "11:00", "11:30", 30),
            ],
        )
        self.save(self.today + timedelta(days=1), [("tomorrow", "09:00", "10:00", 60)])
        now = datetime(2030, 1, 7, 10, 10, tzinfo=timezone.utc)
        with db(write=True) as c:
            days = plan_period(c, self.user, self.today, count=2, now=now)
            stored = c.execute(
                "SELECT content FROM plans WHERE user_id=? AND plan_date=?",
                (self.user, self.today.isoformat()),
            ).fetchone()["content"]
        self.assertEqual(stored, historical)
        self.assertFalse(days[0]["persisted"])
        self.assertTrue(days[0]["active_projection"])
        self.assertEqual(
            step_minutes([s for day in days for s in day["steps"]]),
            {"ended": 30, "ongoing": 30, "later": 30, "tomorrow": 60},
        )
        self.assertEqual(
            next(s for s in days[0]["steps"] if s["task_id"] == "ended")["start"],
            "2030-01-07T10:30:00+00:00",
        )
        self.assertTrue(
            all(datetime.fromisoformat(s["end"]) > now for day in days for s in day["steps"])
        )
        for day in days:
            for a, b in zip(day["steps"], day["steps"][1:], strict=False):
                self.assertLessEqual(
                    datetime.fromisoformat(a["end"]), datetime.fromisoformat(b["start"])
                )

    def test_previous_day_missed_work_refills_unused_space_of_a_future_saved_plan(self):
        self.add_task("missed", 60)
        self.add_task("retained", 60)
        self.save(self.today, [("missed", "09:00", "10:00", 60)])
        tomorrow = self.today + timedelta(days=1)
        history = self.save(tomorrow, [("retained", "09:00", "10:00", 60)])
        with db(write=True) as c:
            result = plan_period(
                c, self.user, tomorrow, now=datetime(2030, 1, 8, 8, tzinfo=timezone.utc)
            )[0]
            stored = c.execute(
                "SELECT content FROM plans WHERE user_id=? AND plan_date=?",
                (self.user, tomorrow.isoformat()),
            ).fetchone()["content"]
        self.assertEqual(stored, history)
        self.assertEqual(step_minutes(result["steps"]), {"retained": 60, "missed": 60})
        self.assertEqual(result["unscheduled"], [])
        self.assertFalse(result["persisted"])
