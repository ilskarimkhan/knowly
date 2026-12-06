"""Comprehensive tests for Block 3: Agent actions and delivery.

Covers:
1. Deterministic conflict detection (intra-batch collisions, inactive tasks, plan disruption).
2. Proposal view conflicts and non-blocking warnings (past deadlines, duration constraints).
3. Conflict detection CLI tool (tools/conflict_detection.py).
4. Atomic batch actions (applying multiple proposal actions in one transaction).
5. Idempotent repeats of batch apply without duplicate tasks or state mutations.
6. One-step undo of proposal actions via task_action_receipts (/api/task-actions/{id}/undo).
7. Message draft confirmation idempotency without duplicate queued jobs.
8. delivery_unknown status prevents worker auto-resend on ambiguous outbound errors.
"""

import hashlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app.agent import proposal_view
from app.db import db, revision
from app.main import app
from app.models import Action, TaskDraft
from app.worker import claim
from tools.conflict_detection import analyze_raw_actions


class AgentActionsDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = str(uuid4())
        self.other = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_FILE_ROOT": self.tmp.name + "/files",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "GROQ_API_KEY": "test",
                "GROQ_MODEL": "test",
                "GEMINI_API_KEY": "test",
                "GEMINI_MODEL": "test",
                "KNOWLY_GEMINI_ENABLED": "1",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_MODE": "hybrid",
                "KNOWLY_OFFLINE": "0",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_STORAGE": "local",
                "DATABASE_URL": "",
            },
        )
        self.env.start()
        with db() as c:
            for u in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)", (u, hashlib.sha256(u.encode()).hexdigest())
                )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def create_task(self, title="Math Homework", minutes=30, deadline="2030-01-10T15:00:00Z"):
        r = await self.client.post(
            "/api/tasks",
            json={"title": title, "duration_minutes": minutes, "deadline": deadline},
        )
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def create_proposal(self, actions, user=None):
        u = user or self.user
        ident = str(uuid4())
        with db(write=True) as c:
            base = revision(c, u)
            envelope = {
                "actions": [
                    a.model_dump(mode="json") if isinstance(a, Action) else a for a in actions
                ],
                "context_documents": [],
                "context_origins": [],
            }
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (ident, u, base, json.dumps(envelope), "pending"),
            )
        return ident

    # 1. Deterministic Conflict Detection: Intra-batch conflicts
    async def test_intra_batch_contradictory_actions_rejected_with_409(self):
        task_id = await self.create_task("History Essay")
        actions = [
            Action(tool="cancel_task", task_id=task_id),
            Action(tool="complete_task", task_id=task_id),
        ]
        prop_id = self.create_proposal(actions)

        response = await self.client.post(f"/api/agent/proposals/{prop_id}/apply")
        self.assertEqual(response.status_code, 409)
        detail = response.json().get("detail", {})
        self.assertEqual(detail.get("code"), "ACTION_CONFLICT")
        conflicts = detail.get("conflicts", [])
        self.assertTrue(any(c.get("code") == "CONTRADICTORY_ACTIONS_SAME_TASK" for c in conflicts))

    # 2. Inactive Task Actions
    async def test_action_on_inactive_task_rejected_with_409(self):
        task_id = await self.create_task("Physics Lab")
        # Cancel the task first
        with db(write=True) as c:
            from app.service import set_status

            set_status(c, self.user, task_id, "cancelled")

        actions = [Action(tool="resize_task", task_id=task_id, duration_minutes=45)]
        prop_id = self.create_proposal(actions)

        response = await self.client.post(f"/api/agent/proposals/{prop_id}/apply")
        self.assertEqual(response.status_code, 409)
        detail = response.json().get("detail", {})
        self.assertEqual(detail.get("code"), "ACTION_CONFLICT")
        conflicts = detail.get("conflicts", [])
        self.assertTrue(any(c.get("code") == "TASK_ALREADY_CANCELLED" for c in conflicts))

    # 3. Plan Disruption Conflict: reducing duration below studied minutes
    async def test_duration_reduction_below_studied_minutes_conflict(self):
        task_id = await self.create_task("Biology Reading", minutes=60)
        with db(write=True) as c:
            # Set studied_minutes = 45 in device_task_progress
            c.execute(
                "INSERT INTO device_task_progress VALUES(?,?,45,45,1) "
                "ON CONFLICT(user_id,task_id) DO UPDATE SET studied_minutes=45,credited_minutes=45",
                (self.user, task_id),
            )

        actions = [Action(tool="resize_task", task_id=task_id, duration_minutes=20)]
        prop_id = self.create_proposal(actions)

        response = await self.client.post(f"/api/agent/proposals/{prop_id}/apply")
        self.assertEqual(response.status_code, 409)
        detail = response.json().get("detail", {})
        self.assertEqual(detail.get("code"), "ACTION_CONFLICT")
        conflicts = detail.get("conflicts", [])
        self.assertTrue(any(c.get("code") == "DURATION_LESS_THAN_STUDIED" for c in conflicts))

    # 4. Proposal View Returns Conflicts and Non-blocking Warnings
    async def test_proposal_view_surfaces_conflicts_and_warnings(self):
        actions = [
            Action(
                tool="create_task",
                task=TaskDraft(
                    title="Overdue Homework",
                    duration_minutes=30,
                    deadline=datetime(2020, 1, 1, 12, 0, tzinfo=timezone.utc),
                ),
            )
        ]
        prop_id = self.create_proposal(actions)

        with db() as c:
            view = proposal_view(c, self.user, prop_id)
            self.assertIn("conflicts", view)
            conflicts = view["conflicts"]
            self.assertTrue(any(c["code"] == "DEADLINE_IN_PAST" for c in conflicts))
            self.assertTrue(all(c["severity"] == "warning" for c in conflicts))

    # 5. Conflict Detection CLI Tool
    async def test_conflict_detection_tool_reports(self):
        actions = [
            {
                "tool": "create_task",
                "task": {
                    "title": "Duplicated Task",
                    "duration_minutes": 30,
                    "deadline": "2030-01-01T12:00:00Z",
                },
            },
            {
                "tool": "create_task",
                "task": {
                    "title": "Duplicated Task",
                    "duration_minutes": 30,
                    "deadline": "2030-01-01T12:00:00Z",
                },
            },
        ]
        with db() as c:
            report = analyze_raw_actions(c, self.user, actions)
            self.assertTrue(report.has_warnings)
            self.assertFalse(report.has_errors)
            self.assertTrue(any(c.code == "DUPLICATE_CREATE_IN_BATCH" for c in report.conflicts))

    # 6. Atomic Batch Apply (multiple actions in one transaction)
    async def test_atomic_batch_apply_multiple_actions(self):
        task_id = await self.create_task("Existing Task", minutes=30)
        actions = [
            Action(
                tool="create_task",
                task=TaskDraft(
                    title="New Batch Task 1",
                    duration_minutes=25,
                    deadline="2030-01-15T12:00:00Z",
                ),
            ),
            Action(
                tool="create_task",
                task=TaskDraft(
                    title="New Batch Task 2",
                    duration_minutes=40,
                    deadline="2030-01-16T12:00:00Z",
                ),
            ),
            Action(tool="resize_task", task_id=task_id, duration_minutes=50),
        ]
        prop_id = self.create_proposal(actions)

        # Apply all 3 actions in one batch via apply_selected
        response = await self.client.post(
            f"/api/agent/proposals/{prop_id}/apply-selected",
            json={
                "expected_version": 0,
                "indices": [0, 1, 2],
                "acknowledge_duplicates": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        res_data = response.json()
        self.assertEqual(res_data["status"], "applied")
        self.assertEqual(res_data["action_states"], ["applied", "applied", "applied"])
        self.assertIn("action_decisions", res_data)

        # Verify all tasks are reflected in database
        tasks_res = await self.client.get("/api/tasks")
        all_titles = {t["title"] for t in tasks_res.json()}
        self.assertIn("New Batch Task 1", all_titles)
        self.assertIn("New Batch Task 2", all_titles)

        # Verify resized task
        with db() as c:
            from app.tasks import view

            t = view(c, self.user, task_id)
            self.assertEqual(t["minutes"], 50)

    # 7. Batch Apply Idempotent Repeat
    async def test_batch_apply_idempotent_repeat(self):
        actions = [
            Action(
                tool="create_task",
                task=TaskDraft(
                    title="Idempotent Task",
                    duration_minutes=30,
                    deadline="2030-02-01T12:00:00Z",
                ),
            )
        ]
        prop_id = self.create_proposal(actions)

        # First apply
        first = await self.client.post(
            f"/api/agent/proposals/{prop_id}/apply-selected",
            json={
                "expected_version": 0,
                "indices": [0],
                "acknowledge_duplicates": True,
            },
        )
        self.assertEqual(first.status_code, 200)
        decisions_first = first.json().get("action_decisions", {})
        task_id_first = decisions_first["0"]["task_id"]

        # Repeated apply with same indices
        second = await self.client.post(
            f"/api/agent/proposals/{prop_id}/apply-selected",
            json={
                "expected_version": 0,
                "indices": [0],
                "acknowledge_duplicates": True,
            },
        )
        self.assertEqual(second.status_code, 200)
        decisions_second = second.json().get("action_decisions", {})
        self.assertEqual(decisions_second["0"]["task_id"], task_id_first)

        # Verify no duplicate task was created
        tasks_res = await self.client.get("/api/tasks")
        matching = [t for t in tasks_res.json() if t["title"] == "Idempotent Task"]
        self.assertEqual(len(matching), 1)

    # 8. One-step Undo of Proposal Action (create_task)
    async def test_one_step_undo_create_task(self):
        actions = [
            Action(
                tool="create_task",
                task=TaskDraft(
                    title="Task To Undo",
                    duration_minutes=35,
                    deadline="2030-03-01T12:00:00Z",
                ),
            )
        ]
        prop_id = self.create_proposal(actions)

        apply_res = await self.client.post(
            f"/api/agent/proposals/{prop_id}/apply-selected",
            json={"expected_version": 0, "indices": [0], "acknowledge_duplicates": True},
        )
        self.assertEqual(apply_res.status_code, 200)
        decisions = apply_res.json()["action_decisions"]
        action_id = decisions["0"]["action_id"]
        task_id = decisions["0"]["task_id"]
        rev_after_apply = apply_res.json()["revision"]

        # Undo the created task via /api/task-actions/{action_id}/undo
        undo_res = await self.client.post(
            f"/api/task-actions/{action_id}/undo",
            json={"expected_revision": rev_after_apply},
        )
        self.assertEqual(undo_res.status_code, 200, undo_res.text)
        self.assertEqual(undo_res.json()["status"], "undone")

        # Verify task is now cancelled in database
        with db() as c:
            from app.tasks import view

            t = view(c, self.user, task_id)
            self.assertEqual(t["status"], "cancelled")

        # Idempotent repeat of undo
        undo_repeat = await self.client.post(
            f"/api/task-actions/{action_id}/undo",
            json={"expected_revision": undo_res.json()["revision"]},
        )
        self.assertEqual(undo_repeat.status_code, 200)
        self.assertEqual(undo_repeat.json()["status"], "undone")

    # 9. One-step Undo of Proposal Action (update_task / resize_task)
    async def test_one_step_undo_resize_task(self):
        task_id = await self.create_task("Original Task", minutes=30)
        actions = [Action(tool="resize_task", task_id=task_id, duration_minutes=90)]
        prop_id = self.create_proposal(actions)

        apply_res = await self.client.post(
            f"/api/agent/proposals/{prop_id}/apply-selected",
            json={"expected_version": 0, "indices": [0], "acknowledge_duplicates": True},
        )
        self.assertEqual(apply_res.status_code, 200)
        action_id = apply_res.json()["action_decisions"]["0"]["action_id"]
        rev_after_apply = apply_res.json()["revision"]

        # Check duration was updated to 90
        with db() as c:
            from app.tasks import view

            self.assertEqual(view(c, self.user, task_id)["minutes"], 90)

        # Undo the resize
        undo_res = await self.client.post(
            f"/api/task-actions/{action_id}/undo",
            json={"expected_revision": rev_after_apply},
        )
        self.assertEqual(undo_res.status_code, 200)
        self.assertEqual(undo_res.json()["status"], "undone")

        # Check duration is restored back to 30
        with db() as c:
            from app.tasks import view

            self.assertEqual(view(c, self.user, task_id)["minutes"], 30)

    # 10. Undo rejected if subsequent mutations occurred
    async def test_undo_rejected_if_subsequently_modified(self):
        task_id = await self.create_task("Task for Conflict Undo", minutes=30)
        actions = [Action(tool="resize_task", task_id=task_id, duration_minutes=45)]
        prop_id = self.create_proposal(actions)

        apply_res = await self.client.post(
            f"/api/agent/proposals/{prop_id}/apply-selected",
            json={"expected_version": 0, "indices": [0], "acknowledge_duplicates": True},
        )
        self.assertEqual(apply_res.status_code, 200)
        action_id = apply_res.json()["action_decisions"]["0"]["action_id"]
        old_revision = apply_res.json()["revision"]

        # Perform another mutation on task
        with db(write=True) as c:
            from app.tasks import TaskCorrection, correct

            correct(
                c,
                self.user,
                task_id,
                TaskCorrection(expected_revision=revision(c, self.user), duration_minutes=60),
            )

        # Attempt to undo old action should fail with 409
        undo_res = await self.client.post(
            f"/api/task-actions/{action_id}/undo",
            json={"expected_revision": old_revision},
        )
        self.assertEqual(undo_res.status_code, 409)

    # 11. Message draft confirm idempotency
    async def test_message_draft_confirm_idempotency(self):
        from app.agent_message_tools import confirm, create
        from app.api_core import MessageDraft
        from app.security import encrypt

        source_id = str(uuid4())
        channel_id = "-100100"
        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (source_id, self.user, "telegram", json.dumps([channel_id])),
            )
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source_id, self.user, "[]"))
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (source_id, self.user, encrypt(json.dumps({"bot_token": "test-bot"}))),
            )
        body = MessageDraft(
            source_id=source_id,
            channel_id=channel_id,
            text="Hello teacher, assignment ready",
            request_id="draft-req-1",
        )
        draft = create(self.user, body)
        draft_id = draft["id"]
        digest = draft["digest"]

        # Confirm draft first time
        first = confirm(self.user, draft_id, digest)
        self.assertEqual(first["status"], "applied")

        # Confirm draft second time (idempotent repeat)
        second = confirm(self.user, draft_id, digest)
        self.assertEqual(second["status"], "applied")

        # Verify only one job exists
        with db() as c:
            jobs = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=? AND dedupe_key=?",
                (self.user, f"agent-message:{draft_id}"),
            ).fetchone()["n"]
            self.assertEqual(jobs, 1)

    # 12. delivery_unknown prevents automatic resend by worker
    async def test_delivery_unknown_prevents_worker_claim(self):
        with db(write=True) as c:
            from app.service import enqueue

            job_id = enqueue(c, self.user, "reply", {"text": "hello"}, "job-test-unknown")
            c.execute("UPDATE jobs SET status='delivery_unknown' WHERE id=?", (job_id,))

        # Worker claim should NOT pick up delivery_unknown
        claimed = claim()
        self.assertIsNone(claimed)


if __name__ == "__main__":
    unittest.main()
