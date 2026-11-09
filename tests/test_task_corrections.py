import hashlib
import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.db import db
from app.main import app


class TaskCorrections(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.other = str(uuid4()), str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_MODE": "local",
                "KNOWLY_NODE_ROLE": "device",
            },
            clear=True,
        )
        self.env.start()
        with db() as c:
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("test-" + self.user, 12345)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )
        result = await self.client.post(
            "/api/tasks",
            json={
                "title": "Алгебра",
                "duration_minutes": 30,
                "deadline": "2030-01-08T18:00:00+05:00",
            },
        )
        self.task = result.json()["id"]

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def current(self):
        response = await self.client.get("/api/tasks/" + self.task)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def correct(self, **fields):
        fields.setdefault("expected_revision", (await self.current())["revision"])
        return await self.client.patch("/api/tasks/" + self.task, json=fields)

    async def test_correction_updates_plan_and_preserves_status(self):
        await self.client.put(
            "/api/timetable",
            json={
                "timezone": "Asia/Qyzylorda",
                "available_windows": [{"weekday": 0, "start": "16:00", "end": "18:00"}],
            },
        )
        preview = (await self.client.get("/api/plan/today?plan_date=2030-01-07")).json()
        saved = await self.client.post(
            "/api/plan/save",
            json={
                "plan_date": "2030-01-07",
                "expected_version": 0,
                "expected_revision": preview["revision"],
            },
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        edited = await self.correct(
            duration_minutes=55,
            deadline="2030-01-09T18:00:00+05:00",
            not_before="2030-01-07T16:20:00+05:00",
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["minutes"], 55)
        self.assertEqual(edited.json()["deadline"], "2030-01-09T13:00:00+00:00")
        self.assertEqual(edited.json()["status"], "scheduled")
        stale = (await self.client.get("/api/plan/saved/2030-01-07")).json()
        self.assertTrue(stale["stale"])
        new_plan = (await self.client.get("/api/plan/today?plan_date=2030-01-07")).json()
        self.assertEqual(sum(step["duration_minutes"] for step in new_plan["steps"]), 55)

    async def test_cas_rejects_stale_edit_and_cannot_access_foreign_task(self):
        revision = (await self.current())["revision"]
        self.assertEqual(
            (await self.correct(expected_revision=revision, duration_minutes=35)).status_code, 200
        )
        stale = await self.correct(expected_revision=revision, title="Lost edit")
        self.assertEqual(stale.status_code, 409, stale.text)
        headers = {"Authorization": "Bearer " + self.other}
        self.assertEqual(
            (await self.client.get("/api/tasks/" + self.task, headers=headers)).status_code, 404
        )
        self.assertEqual(
            (
                await self.client.patch(
                    "/api/tasks/" + self.task,
                    headers=headers,
                    json={"expected_revision": 0, "title": "Foreign edit"},
                )
            ).status_code,
            404,
        )
        self.assertEqual((await self.current())["title"], "Алгебра")

    async def test_invalid_fields_rollback_without_changing_revision(self):
        before = await self.current()
        for fields in (
            {"deadline": None},
            {"title": None},
            {"deadline": "2030-01-10T18:00:00"},
            {"not_before": "2030-01-10T18:00:00Z"},
            {"duration_minutes": 0},
            {"message_id": "replace-lineage"},
            {},
        ):
            result = await self.correct(**fields)
            self.assertEqual(result.status_code, 422, result.text)
            self.assertEqual(await self.current(), before)

    async def test_noop_and_clear_not_before(self):
        before = await self.current()
        result = await self.correct(duration_minutes=30, deadline="2030-01-08T13:00:00Z")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["revision"], before["revision"])
        self.assertEqual((await self.correct(not_before="2030-01-07T10:00:00Z")).status_code, 200)
        cleared = await self.correct(not_before=None)
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(cleared.json()["not_before"])

    async def test_evidence_lineage_and_learning_history_survive_correction(self):
        document, proposal, resource, attempt = (str(uuid4()) for _ in range(4))
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, self.user, "source.txt", "txt", "{}", "Алгебра: 30 минут"),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (self.user, document),
            )
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)", (proposal, self.user, 0, "[]", "applied")
            )
            c.execute(
                "INSERT INTO task_evidence VALUES(?,?,?,?,?,?,?)",
                (
                    self.task,
                    self.user,
                    document,
                    proposal,
                    "Алгебра: 30 минут",
                    "paragraph:1",
                    "[]",
                ),
            )
            c.execute("INSERT INTO task_lineage VALUES(?,?,?)", (self.task, self.user, document))
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)", (resource, self.user, self.task, "{}")
            )
            c.execute(
                "INSERT INTO attempts VALUES(?,?,?,?,?,?,?)",
                (attempt, self.user, resource, "q1", "request1", 1, "2026-10-26T00:00:00Z"),
            )
        edited = await self.correct(title="Квадратные уравнения", duration_minutes=40)
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertTrue(edited.json()["study_materials_may_be_outdated"])
        self.assertTrue((await self.current())["study_materials_may_be_outdated"])
        later = await self.correct(duration_minutes=45)
        self.assertTrue(later.json()["study_materials_may_be_outdated"])
        noop = await self.correct(duration_minutes=45)
        self.assertTrue(noop.json()["study_materials_may_be_outdated"])
        evidence = (await self.client.get(f"/api/tasks/{self.task}/evidence")).json()
        self.assertEqual(set(evidence["corrected_fields"]), {"title", "duration_minutes"})
        self.assertEqual(evidence["quote"], "Алгебра: 30 минут")
        with db(write=True) as c:
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,))
        self.assertEqual(
            (await self.client.get(f"/api/tasks/{self.task}/evidence")).status_code, 403
        )
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT document_id FROM task_lineage WHERE task_id=?", (self.task,)
                ).fetchone()["document_id"],
                document,
            )
            self.assertIsNotNone(
                c.execute("SELECT id FROM attempts WHERE id=?", (attempt,)).fetchone()
            )


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class TaskPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()

    def test_concurrent_reads_pair_task_fields_with_their_actual_revision(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from app.models import Task
        from app.service import add_task
        from app.tasks import TaskCorrection, correct, view

        user = str(uuid4())
        with db(write=True) as c:
            c.execute("INSERT INTO users VALUES(?,?)", (user, "task-cas-" + user))
            ident = add_task(
                c, user, Task(title="v0", duration_minutes=30, deadline="2030-01-10T18:00:00Z")
            )
            base = view(c, user, ident)["revision"]
        barrier = Barrier(2)

        def write():
            barrier.wait()
            for index in range(1, 21):
                with db(write=True) as c:
                    correct(
                        c,
                        user,
                        ident,
                        TaskCorrection(
                            expected_revision=base + index - 1,
                            title=f"v{index}",
                            duration_minutes=30 + index,
                        ),
                    )

        def read():
            barrier.wait()
            for _ in range(60):
                with db(read_only=True) as c:
                    result = view(c, user, ident)
                version = result["revision"] - base
                self.assertEqual(result["title"], f"v{version}")
                self.assertEqual(result["minutes"], 30 + version)

        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(write), pool.submit(read)]
            for task in tasks:
                task.result(timeout=30)
