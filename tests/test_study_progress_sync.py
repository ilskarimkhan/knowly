"""Read-only canonical session totals on synchronized devices."""

import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.db import db
from app.models import Task
from app.service import add_task
from app.study_progress_sync import (
    apply_progress,
    guard_enable,
    guard_local_writes,
    progress_snapshot,
    require_known_progress,
)
from app.sync import PROTOCOL, apply_data, apply_remote_policy, remember, run
from app.tasks import view
from tests import test_offline as offline_fixture
from tests import test_sync_integrity as fixture


class StudyProgressSync(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.SyncIntegrity.setUp
    tearDown = fixture.SyncIntegrity.tearDown

    def task(self):
        with db(write=True) as c:
            return add_task(
                c,
                self.user,
                Task(title="Local title", duration_minutes=30, deadline="2030-01-10T12:00:00Z"),
            )

    def remote(self, task, seq=10, studied=20, credited=20):
        return {
            "entity_type": "task",
            "entity_id": task,
            "version": seq,
            "seq": seq,
            "deleted": False,
            "payload": {
                "task": {
                    "title": "Canonical title",
                    "duration_minutes": 30,
                    "deadline": "2030-01-10T12:00:00Z",
                },
                "status": "scheduled",
                "not_before": None,
                "progress": {
                    "version": 1,
                    "studied_minutes": studied,
                    "credited_minutes": credited,
                },
                "provenance": {
                    "version": 1,
                    "policy_revision": seq,
                    "origins": [{"kind": "user", "id": task, "scope": "source", "allowed": True}],
                },
            },
        }

    async def test_mirror_sequence_cannot_roll_back_but_void_can_reduce_credit(self):
        task = self.task()
        with db(write=True) as c:
            apply_progress(c, self.user, self.remote(task))
            apply_progress(c, self.user, self.remote(task, seq=9, studied=0, credited=0))
            apply_progress(c, self.user, self.remote(task, seq=10, studied=1, credited=1))
            self.assertEqual(view(c, self.user, task)["remaining_minutes"], 10)
            apply_progress(c, self.user, self.remote(task, seq=11, studied=0, credited=0))
            self.assertEqual(view(c, self.user, task)["remaining_minutes"], 30)

    async def test_server_does_not_trust_client_progress_aggregate(self):
        task = self.task()
        with db(write=True) as c, patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}):
            incoming = self.remote(task)
            apply_data(c, self.user, "task", task, incoming["payload"], False)
            apply_progress(c, self.user, incoming)
            self.assertEqual(view(c, self.user, task)["remaining_minutes"], 30)
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM device_task_progress WHERE user_id=?", (self.user,)
                ).fetchone()
            )

    async def test_protocol_two_cache_requires_refresh_before_planning(self):
        task = self.task()
        remote = self.remote(task)
        with db(write=True) as c:
            remember(c, self.user, remote)
            with self.assertRaises(HTTPException) as caught:
                require_known_progress(c, self.user, task)
            self.assertEqual(caught.exception.detail["code"], "SYNC_PROGRESS_UPGRADE_REQUIRED")
            # seed/snapshot must remain usable so this cache can be upgraded.
            self.assertEqual(progress_snapshot(c, self.user, task)["credited_minutes"], 0)
            apply_progress(c, self.user, remote)
            require_known_progress(c, self.user, task)
            self.assertEqual(view(c, self.user, task)["remaining_minutes"], 10)

    async def test_linked_device_cannot_record_even_after_disabling_sync(self):
        with db(write=True) as c:
            for enabled in (1, 0):
                c.execute(
                    "UPDATE sync_settings SET enabled=? WHERE user_id=?", (enabled, self.user)
                )
                with self.assertRaises(HTTPException) as caught:
                    guard_local_writes(c, self.user)
                self.assertEqual(caught.exception.detail["code"], "STUDY_SESSIONS_CANONICAL_ONLY")
            c.execute("DELETE FROM sync_settings WHERE user_id=?", (self.user,))
            guard_local_writes(c, self.user)

    async def test_local_sessions_block_enable_instead_of_silently_merging(self):
        from app.db import revision
        from app.study_sessions import record

        task = self.task()
        with db(write=True) as c:
            c.execute("DELETE FROM sync_settings WHERE user_id=?", (self.user,))
            record(c, self.user, task, 15, revision(c, self.user), "local-study")
            with self.assertRaises(HTTPException) as caught:
                guard_enable(c, self.user)
            self.assertEqual(
                caught.exception.detail["code"], "LOCAL_STUDY_SESSIONS_REQUIRE_SEPARATE_PROFILE"
            )
        from app.main import app

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer token"},
        ) as client:
            response = await client.put(
                "/api/sync/settings", json={"enabled": False, "remote_user_id": self.remote_user}
            )
        self.assertEqual(response.status_code, 409, response.text)
        with db() as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM sync_settings WHERE user_id=?", (self.user,)).fetchone()
            )
            guard_local_writes(c, self.user)

    async def test_first_pull_applies_progress_after_parent_is_created(self):
        task = str(uuid4())
        remote = self.remote(task)

        def respond(request):
            if request.url.path == "/api/sync/identity":
                return httpx.Response(200, json={"user_id": self.remote_user, "protocol": PROTOCOL})
            return httpx.Response(
                200, json={"items": [remote], "next_cursor": 10, "has_more": False}
            )

        await run(self.user, "token", httpx.MockTransport(respond))
        with db() as c:
            task_view = view(c, self.user, task)
            self.assertEqual(task_view["remaining_minutes"], 10)
            self.assertEqual(task_view["studied_minutes"], 20)
            self.assertEqual(task_view["status"], "scheduled")

    async def test_progress_applies_despite_task_content_conflict(self):
        task = self.task()
        remote = self.remote(task)
        with db() as c:
            before = c.execute(
                "SELECT revision FROM user_state WHERE user_id=?", (self.user,)
            ).fetchone()["revision"]

        def respond(request):
            if request.url.path == "/api/sync/identity":
                return httpx.Response(200, json={"user_id": self.remote_user, "protocol": PROTOCOL})
            if request.url.path == "/api/sync/push":
                return httpx.Response(200, json={"status": "conflict", "current": remote})
            return httpx.Response(
                200, json={"items": [remote], "next_cursor": 10, "has_more": False}
            )

        await run(self.user, "token", httpx.MockTransport(respond))
        with db() as c:
            current = view(c, self.user, task)
            self.assertEqual(current["title"], "Local title")
            self.assertEqual(current["remaining_minutes"], 10)
            self.assertIsNotNone(
                c.execute(
                    "SELECT 1 FROM sync_conflicts WHERE user_id=? AND entity_id=?",
                    (self.user, task),
                ).fetchone()
            )
            self.assertGreater(current["revision"], before)
            # Mirroring must not enqueue a second task update for the same pull.
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM sync_outbox WHERE user_id=? AND entity_type='task' AND entity_id=?",
                    (self.user, task),
                ).fetchone()["n"],
                1,
            )

    async def test_protocol_two_peer_rejected_before_transfer(self):
        calls = []

        def respond(request):
            calls.append(request.url.path)
            return httpx.Response(200, json={"user_id": self.remote_user, "protocol": 2})

        with self.assertRaises(HTTPException) as caught:
            await run(self.user, "token", httpx.MockTransport(respond))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(calls, ["/api/sync/identity"])

    async def test_missing_or_invalid_canonical_totals_fail_closed(self):
        task = self.task()
        for value in (
            None,
            {"version": 1, "studied_minutes": True, "credited_minutes": 0},
            {"version": 1, "studied_minutes": 1, "credited_minutes": 2},
        ):
            remote = self.remote(task)
            remote["payload"]["progress"] = value
            with db(write=True) as c, self.assertRaises(HTTPException):
                apply_remote_policy(c, self.user, remote)
        with db() as c:
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM device_task_progress WHERE user_id=?", (self.user,)
                ).fetchone()
            )


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class StudyProgressPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()

    def setUp(self):
        self.user = str(uuid4())
        with db(write=True) as c:
            c.execute("INSERT INTO users VALUES(?,?)", (self.user, self.user))
            self.task_id = add_task(
                c,
                self.user,
                Task(title="Local title", duration_minutes=30, deadline="2030-01-10T12:00:00Z"),
            )

    remote = StudyProgressSync.remote

    def test_progress_sequence_and_void_reduction_on_selected_connection(self):
        # Opening before the device override preserves the selected PostgreSQL
        # engine; a real device otherwise correctly chooses its SQLite cache.
        with db(write=True) as c, patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "device"}):
            apply_progress(c, self.user, self.remote(self.task_id))
            apply_progress(c, self.user, self.remote(self.task_id, seq=9, studied=0, credited=0))
            self.assertEqual(view(c, self.user, self.task_id)["remaining_minutes"], 10)
            apply_progress(c, self.user, self.remote(self.task_id, seq=11, studied=0, credited=0))
            self.assertEqual(view(c, self.user, self.task_id)["remaining_minutes"], 30)

    def test_server_ignores_aggregate_and_device_rejects_legacy_unknown(self):
        with db(write=True) as c:
            remote = self.remote(self.task_id)
            apply_progress(c, self.user, remote)
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM device_task_progress WHERE user_id=?", (self.user,)
                ).fetchone()
            )
            remember(c, self.user, remote)
            with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "device"}):
                with self.assertRaises(HTTPException):
                    require_known_progress(c, self.user, self.task_id)
                apply_progress(c, self.user, remote)
                require_known_progress(c, self.user, self.task_id)
                self.assertEqual(view(c, self.user, self.task_id)["credited_minutes"], 20)


class CanonicalSessionSync(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = offline_fixture.Offline.asyncSetUp
    asyncTearDown = offline_fixture.Offline.asyncTearDown
    task = offline_fixture.Offline.task

    async def test_canonical_record_and_void_roundtrip_without_duplicating_ledger(self):
        from app.db import revision
        from app.study_sessions import record, void

        task = await self.task()
        await run(self.user, self.remote_token, self.remote)
        with patch.dict(os.environ, self.remote_env), db(write=True) as c:
            receipt = record(
                c, self.remote_user, task, 15, revision(c, self.remote_user), "canonical-study"
            )
        await run(self.user, self.remote_token, self.remote)
        current = (await self.client.get("/api/tasks/" + task)).json()
        self.assertEqual(current["remaining_minutes"], 15)
        self.assertEqual(current["studied_minutes"], 15)
        response = await self.client.post(
            f"/api/tasks/{task}/study-sessions",
            json={
                "minutes": 5,
                "expected_revision": current["revision"],
                "request_id": "device-study",
            },
        )
        self.assertEqual(response.status_code, 409, response.text)
        with db() as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM study_sessions WHERE user_id=?", (self.user,)).fetchone()
            )
        with patch.dict(os.environ, self.remote_env), db(write=True) as c:
            void(c, self.remote_user, receipt["session_id"], revision(c, self.remote_user))
        await run(self.user, self.remote_token, self.remote)
        refreshed = (await self.client.get("/api/tasks/" + task)).json()
        self.assertEqual(refreshed["remaining_minutes"], 30)
        self.assertEqual(refreshed["studied_minutes"], 0)
