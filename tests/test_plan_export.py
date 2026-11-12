"""Authenticated calendar snapshots preserve plan boundaries and event text."""

import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from icalendar import Calendar

from app.db import db
from app.models import Schedule, Task
from app.service import add_task, save_schedule
from tests import test_connector_regressions as fixture
from tests.test_miniapp import signed


class PlanExport(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source

    async def asyncSetUp(self):
        await fixture.ConnectorRegressions.asyncSetUp(self)
        self.bot, credentials = await self.source("telegram", ["77"])
        self.init = signed(credentials["bot_token"])
        self.other = str(uuid4())
        self.title = "Алгебра, тест; задача\nBEGIN:VEVENT\nSUMMARY:фальшивое событие"
        schedule = Schedule(
            timezone="Asia/Qyzylorda",
            available_windows=[
                {"weekday": day, "start": "00:00", "end": "23:59"} for day in range(7)
            ],
        )
        deadline = datetime.now(timezone.utc) + timedelta(days=3)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.other, hashlib.sha256(self.other.encode()).hexdigest()),
            )
            save_schedule(c, self.user, schedule)
            save_schedule(c, self.other, schedule)
            self.task = add_task(
                c, self.user, Task(title=self.title, duration_minutes=30, deadline=deadline)
            )
            add_task(
                c,
                self.other,
                Task(title="Чужая личная задача", duration_minutes=30, deadline=deadline),
            )

    def events(self, response):
        calendar = Calendar.from_ical(response.content)
        return list(calendar.walk("VEVENT"))

    async def test_authenticated_export_is_valid_private_snapshot(self):
        response = await self.client.get("/api/plan/export.ics")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.headers["content-type"].startswith("text/calendar"))
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        events = self.events(response)
        self.assertGreaterEqual(len(events), 1)
        self.assertTrue(all(str(item["summary"]) == self.title for item in events))
        self.assertNotIn("Чужая личная задача", response.text)
        self.assertEqual(response.content.count(b"BEGIN:VEVENT\r\n"), len(events))
        self.assertTrue(all(len(line) <= 75 for line in response.content.split(b"\r\n")))
        for item in events:
            self.assertIsNotNone(item.decoded("dtstart").tzinfo)
            self.assertLess(item.decoded("dtstart"), item.decoded("dtend"))
        from app.plan_export import build

        fixed = datetime.now(timezone.utc)
        with db(write=True) as c:
            first = Calendar.from_ical(build(c, self.user, now=fixed))
        with db(write=True) as c:
            again = Calendar.from_ical(build(c, self.user, now=fixed))
        self.assertEqual(
            [str(item["uid"]) for item in first.walk("VEVENT")],
            [str(item["uid"]) for item in again.walk("VEVENT")],
        )
        with db(read_only=True) as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM plans").fetchone()["n"], 0)

    async def test_miniapp_binding_is_required_and_only_shows_owner_data(self):
        url = f"/mini/{self.bot}/plan/export.ics"
        response = await self.client.post(url, json={"init_data": self.init})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(all(str(item["summary"]) == self.title for item in self.events(response)))
        invalid = await self.client.post(url, json={"init_data": signed("123:test-token", uid=88)})
        self.assertEqual(invalid.status_code, 403, invalid.text)
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.bot,))
        disabled = await self.client.post(url, json={"init_data": self.init})
        self.assertEqual(disabled.status_code, 403, disabled.text)

    async def test_export_rechecks_task_provenance_and_authentication(self):
        self.assertEqual(
            (
                await self.client.get("/api/plan/export.ics", headers={"Authorization": ""})
            ).status_code,
            401,
        )
        with db(write=True) as c:
            c.execute(
                "UPDATE artifact_origins SET origin_kind='unverified' "
                "WHERE user_id=? AND artifact_kind='task' AND artifact_id=?",
                (self.user, self.task),
            )
        with patch("app.plan_export.Calendar") as calendar:
            response = await self.client.get("/api/plan/export.ics")
            self.assertEqual(response.status_code, 403, response.text)
            calendar.assert_not_called()
        mini = await self.client.post(
            f"/mini/{self.bot}/plan/export.ics", json={"init_data": self.init}
        )
        self.assertEqual(mini.status_code, 403, mini.text)

    async def test_other_account_cannot_get_first_users_plan(self):
        response = await self.client.get(
            "/api/plan/export.ics", headers={"Authorization": "Bearer " + self.other}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(
            all(str(item["summary"]) == "Чужая личная задача" for item in self.events(response))
        )
        self.assertNotIn("фальшивое событие", response.text)

    async def test_export_matches_weekly_plan_projection(self):
        plan = await self.client.get("/api/plan/today", params={"view": "week"})
        response = await self.client.get("/api/plan/export.ics")
        self.assertEqual(plan.status_code, 200, plan.text)
        self.assertEqual(response.status_code, 200, response.text)
        steps = [step for day in plan.json()["days"] for step in day["steps"]]
        events = self.events(response)
        self.assertEqual(len(steps), len(events))
        for step, event in zip(steps, events, strict=True):
            start = datetime.fromisoformat(step["start"])
            self.assertLess(abs((event.decoded("dtstart") - start).total_seconds()), 5)

    def test_large_or_invalid_plans_fail_before_export(self):
        from app.plan_export import MAX_EVENTS, build

        class Zone:
            timezone = "UTC"

        with (
            patch("app.plan_export.load_schedule", return_value=Zone()),
            patch("app.plan_export.plan_period", return_value=[{"steps": [{}] * (MAX_EVENTS + 1)}]),
            self.assertRaises(HTTPException) as error,
        ):
            build(None, self.user)
        self.assertEqual(error.exception.status_code, 413)
        invalid = {
            "task_id": str(uuid4()),
            "title": "Задача",
            "start": "2030-01-01T12:00:00",
            "end": "2030-01-01T13:00:00Z",
        }
        with (
            patch("app.plan_export.load_schedule", return_value=Zone()),
            patch("app.plan_export.plan_period", return_value=[{"steps": [invalid]}]),
            patch("app.plan_export.origins_for", return_value=[]),
            patch("app.plan_export.require"),
            self.assertRaises(HTTPException) as error,
        ):
            build(None, self.user)
        self.assertEqual(error.exception.status_code, 409)
