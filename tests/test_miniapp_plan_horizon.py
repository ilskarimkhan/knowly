"""Authenticated, non-persistent planning horizon for the Telegram Mini App."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.db import db, revision
from app.models import Task
from app.service import add_task
from tests import test_plan_export as fixtures
from tests.test_miniapp import signed


class MiniPlanHorizon(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.PlanExport.asyncSetUp
    asyncTearDown = fixtures.PlanExport.asyncTearDown
    source = fixtures.PlanExport.source

    async def horizon(self, **values):
        return await self.client.post(
            f"/mini/{self.bot}/plan/horizon", json={"init_data": self.init, **values}
        )

    async def test_private_horizon_paces_without_saving_and_keeps_accounts_separate(self):
        response = await self.horizon(days=14, max_daily_minutes=30)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        value = response.json()
        self.assertEqual(value["timezone"], "Asia/Qyzylorda")
        self.assertEqual(len(value["days"]), 14)
        self.assertTrue(all(day["scheduled_minutes"] <= 30 for day in value["days"]))
        self.assertEqual(value["horizon_metrics"]["total_study_minutes"], 30)
        self.assertNotIn("Чужая личная задача", response.text)
        self.assertNotIn("task_allocations", value)
        with db() as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM plans").fetchone()["n"], 0)

    async def test_alerts_show_actual_incomplete_work_and_do_not_claim_success(self):
        with db(write=True) as c:
            c.execute("UPDATE schedules SET slots=? WHERE user_id=?", (json.dumps([]), self.user))
        response = await self.horizon(days=7)
        self.assertEqual(response.status_code, 200, response.text)
        value = response.json()
        self.assertEqual(value["horizon_metrics"]["total_study_minutes"], 0)
        self.assertEqual(len(value["deadline_alerts"]), 1)
        self.assertEqual(value["deadline_alerts"][0]["title"], self.title)
        self.assertEqual(value["deadline_alerts"][0]["deficit_minutes"], 30)
        self.assertFalse(value["deadline_alerts_truncated"])

    async def test_alert_list_is_bounded_and_reports_truncation(self):
        with db(write=True) as c:
            c.execute("UPDATE schedules SET slots=? WHERE user_id=?", (json.dumps([]), self.user))
            deadline = datetime.now(timezone.utc) + timedelta(days=3)
            for i in range(21):
                add_task(
                    c, self.user, Task(title=f"Задание {i}", duration_minutes=30, deadline=deadline)
                )
        response = await self.horizon(days=7)
        self.assertEqual(response.status_code, 200, response.text)
        value = response.json()
        self.assertEqual(value["horizon_metrics"]["deadline_alerts_count"], 22)
        self.assertEqual(len(value["deadline_alerts"]), 20)
        self.assertTrue(value["deadline_alerts_truncated"])

    async def test_saved_sessions_are_preserved_even_when_over_simulated_limit(self):
        with db(write=True) as c:
            add_task(
                c,
                self.user,
                Task(
                    title="Длинное занятие",
                    duration_minutes=90,
                    deadline=datetime.now(timezone.utc) + timedelta(days=3),
                ),
            )
            current = revision(c, self.user)
        tomorrow = (
            datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Qyzylorda")).date()
            + timedelta(days=1)
        ).isoformat()
        saved = await self.client.post(
            "/api/plan/save",
            json={"plan_date": tomorrow, "expected_revision": current, "expected_version": 0},
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        with db() as c:
            before = c.execute(
                "SELECT content FROM plans WHERE user_id=? AND plan_date=?", (self.user, tomorrow)
            ).fetchone()["content"]
        response = await self.horizon(days=7, max_daily_minutes=30)
        self.assertEqual(response.status_code, 200, response.text)
        day = next(item for item in response.json()["days"] if item["plan_date"] == tomorrow)
        self.assertTrue(day["pacing_over_limit"])
        self.assertGreater(day["scheduled_minutes"], 30)
        with db() as c:
            after = c.execute(
                "SELECT content FROM plans WHERE user_id=? AND plan_date=?", (self.user, tomorrow)
            ).fetchone()["content"]
        self.assertEqual(after, before)

    async def test_invalid_input_foreign_user_and_revoked_task_fail_closed(self):
        for invalid in (
            {"days": 0},
            {"days": 31},
            {"days": "7"},
            {"max_daily_minutes": 29},
            {"max_daily_minutes": 721},
            {"max_daily_minutes": "30"},
        ):
            response = await self.horizon(**invalid)
            self.assertEqual(response.status_code, 422, response.text)
        denied = await self.client.post(
            f"/mini/{self.bot}/plan/horizon", json={"init_data": signed("123:test-token", uid=88)}
        )
        self.assertEqual(denied.status_code, 403, denied.text)
        with db(write=True) as c:
            c.execute(
                "UPDATE artifact_origins SET origin_kind='unverified' WHERE user_id=? AND artifact_kind='task' AND artifact_id=?",
                (self.user, self.task),
            )
        denied = await self.horizon()
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertNotIn(self.title, denied.text)
        self.assertEqual(denied.json()["detail"]["code"], "PLAN_SOURCE_UNAVAILABLE")
        weekly = await self.client.post(f"/mini/{self.bot}/plan", json={"init_data": self.init})
        self.assertEqual(weekly.status_code, 403, weekly.text)
        self.assertNotIn(self.title, weekly.text)
        self.assertEqual(weekly.json()["detail"]["code"], "PLAN_SOURCE_UNAVAILABLE")
