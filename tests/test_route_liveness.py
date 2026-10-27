"""A stalled SQL call must leave HTTP and local Telegram navigation responsive."""

import asyncio
import hashlib
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

import httpx

from app.blocking import run
from app.db import Connection, db
from app.main import app
from app.models import Schedule, Task
from app.service import add_task, save_schedule
from app.telegram_ui import render


class RouteLiveness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.environment = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.folder.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "local",
                "KNOWLY_AUTH_MODE": "local",
            },
            clear=True,
        )
        self.environment.start()
        self.user = "route-liveness"
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            save_schedule(
                c,
                self.user,
                Schedule(
                    timezone="UTC",
                    available_windows=[{"weekday": 1, "start": "09:00", "end": "12:00"}],
                ),
            )
            self.task = add_task(
                c,
                self.user,
                Task(title="Original", duration_minutes=30, deadline="2030-01-02T18:00:00Z"),
            )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.environment.stop()
        self.folder.cleanup()

    async def assert_sql_wait_leaves_navigation_live(self, url, sql_fragment):
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        release = threading.Event()
        execute = Connection.execute

        def delayed(connection, sql, args=()):
            if sql_fragment in sql:
                loop.call_soon_threadsafe(entered.set)
                if not release.wait(3):
                    raise AssertionError("SQL watchdog released an unresponsive request")
            return execute(connection, sql, args)

        # A watchdog also frees a regressed route that blocks the event loop itself.
        watchdog = threading.Timer(2, release.set)
        watchdog.start()
        pending = None
        try:
            with patch.object(Connection, "execute", delayed):
                pending = asyncio.create_task(self.client.get(url))
                await asyncio.wait_for(entered.wait(), 1)
                health, menu = await asyncio.wait_for(
                    asyncio.gather(self.client.get("/health"), run(render, self.user, "menu")),
                    1,
                )
                self.assertEqual(health.status_code, 200)
                self.assertEqual(health.json()["status"], "ok")
                self.assertIn("Knowly", menu[0])
                self.assertFalse(release.is_set(), "Navigation waited for blocked SQL")
                self.assertFalse(pending.done())
                release.set()
                response = await asyncio.wait_for(pending, 2)
                self.assertEqual(response.status_code, 200, response.text)
        finally:
            release.set()
            watchdog.cancel()
            watchdog.join()
            if pending is not None:
                await asyncio.gather(pending, return_exceptions=True)

    async def test_plan_sql_wait_leaves_health_and_menu_live(self):
        await self.assert_sql_wait_leaves_navigation_live(
            "/api/plan/today?plan_date=2030-01-01", "SELECT s.*,d.blocked,d.exceptions"
        )

    async def test_tasks_sql_wait_leaves_health_and_menu_live(self):
        await self.assert_sql_wait_leaves_navigation_live("/api/tasks", "SELECT t.*,d.status")

    async def test_offloaded_writes_preserve_cas_conflicts_and_stale_saved_plan(self):
        preview = await self.client.get("/api/plan/today?plan_date=2030-01-01")
        self.assertEqual(preview.status_code, 200, preview.text)
        revision = preview.json()["revision"]
        body = {"plan_date": "2030-01-01", "expected_version": 0, "expected_revision": revision}
        saved = await self.client.post("/api/plan/save", json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["version"], 1)
        version_conflict = await self.client.post("/api/plan/save", json=body)
        self.assertEqual(version_conflict.status_code, 409)
        self.assertEqual(version_conflict.json(), {"detail": "Plan version conflict"})
        corrected = await self.client.patch(
            f"/api/tasks/{self.task}", json={"expected_revision": revision, "title": "Updated"}
        )
        self.assertEqual(corrected.status_code, 200, corrected.text)
        current = corrected.json()["revision"]
        self.assertGreater(current, revision)
        stale = await self.client.patch(
            f"/api/tasks/{self.task}", json={"expected_revision": revision, "title": "Stale"}
        )
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(
            stale.json(), {"detail": {"code": "TASK_REVISION_CONFLICT", "revision": current}}
        )
        body["expected_version"] = 1
        stale_plan = await self.client.post("/api/plan/save", json=body)
        self.assertEqual(stale_plan.status_code, 409)
        self.assertEqual(
            stale_plan.json(), {"detail": "Tasks or timetable changed; refresh preview"}
        )
        stored = await self.client.get("/api/plan/saved/2030-01-01")
        self.assertEqual(stored.status_code, 200, stored.text)
        self.assertTrue(stored.json()["stale"])
        detail = await self.client.get(f"/api/tasks/{self.task}")
        self.assertEqual(detail.json()["title"], "Updated")
