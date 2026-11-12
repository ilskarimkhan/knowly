"""Synthetic end-to-end Mini App flow; no live providers or user data."""

import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from app.db import db
from app.models import AgentReply, Schedule, StudyPack
from app.service import save_schedule
from tests import test_connector_regressions as fixtures
from tests.test_miniapp import signed


class MiniAppUserJourney(unittest.IsolatedAsyncioTestCase):
    source = fixtures.ConnectorRegressions.source

    async def asyncSetUp(self):
        await fixtures.ConnectorRegressions.asyncSetUp(self)
        self.local_files = patch.dict(os.environ, {"KNOWLY_FILE_ROOT": self.tmp.name + "/files"})
        self.local_files.start()
        self.bot, creds = await self.source("telegram", ["77"])
        self.token = signed(creds["bot_token"])
        self.url = "/mini/" + self.bot
        self.deadline = (datetime.now(timezone.utc) + timedelta(days=3)).replace(
            hour=20, minute=0, second=0, microsecond=0
        )
        self.quote = (
            "Геометрия: решить задачу 12. Дедлайн "
            + self.deadline.isoformat()
            + ". Длительность 25 минут."
        )
        with db(write=True) as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            save_schedule(
                c,
                self.user,
                Schedule(
                    timezone="UTC",
                    available_windows=[
                        {"weekday": weekday, "start": "08:00", "end": "20:00"}
                        for weekday in range(7)
                    ],
                ),
            )

    async def asyncTearDown(self):
        self.local_files.stop()
        await fixtures.ConnectorRegressions.asyncTearDown(self)

    async def test_file_to_reviewed_task_plan_and_source_revocation(self):
        reply = AgentReply(
            reply="Проверьте задание",
            actions=[
                {
                    "tool": "create_task",
                    "task": {
                        "title": "Геометрия: задача 12",
                        "duration_minutes": 25,
                        "deadline": self.deadline.isoformat(),
                    },
                    "evidence": self.quote,
                }
            ],
        )
        with patch("app.continuation_agent.ai.generate", AsyncMock(return_value=reply)) as model:
            uploaded = await self.client.post(
                self.url + "/document/upload",
                data={"init_data": self.token, "index_document": "false"},
                files={"file": ("journey.txt", self.quote.encode(), "text/plain")},
            )
            self.assertEqual(uploaded.status_code, 201, uploaded.text)
            document = uploaded.json()["id"]
            body = {"init_data": self.token, "document_id": document, "request_id": "journey"}
            denied = await self.client.post(self.url + "/document/extract", json=body)
            self.assertEqual(denied.status_code, 403, denied.text)
            model.assert_not_awaited()
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                    (self.user, "groq", "extraction", time.time() + 3600),
                )
            extracted = await self.client.post(self.url + "/document/extract", json=body)
            self.assertEqual(extracted.status_code, 200, extracted.text)
            proposal_id = extracted.json()["proposal_id"]
            self.assertIsNotNone(proposal_id)
            self.assertEqual((await self.client.get("/api/tasks")).json(), [])
            listed = await self.client.post(self.url + "/proposals", json={"init_data": self.token})
            self.assertEqual(listed.status_code, 200, listed.text)
            proposal = next(
                item for item in listed.json()["items"] if item["proposal_id"] == proposal_id
            )
            self.assertEqual(proposal["actions"][0]["evidence"], self.quote)
            self.assertEqual(proposal["issues"], [[]])
            apply = {
                "init_data": self.token,
                "proposal_id": proposal_id,
                "expected_version": proposal["version"],
                "indices": [0],
                "review_token": proposal["review_tokens"][0],
            }
            bad = await self.client.post(
                self.url + "/proposal/apply", json={**apply, "review_token": "0" * 64}
            )
            self.assertEqual(bad.status_code, 409, bad.text)
            self.assertEqual((await self.client.get("/api/tasks")).json(), [])
            result = await self.client.post(self.url + "/proposal/apply", json=apply)
            self.assertEqual(result.status_code, 200, result.text)
            task_id = result.json()["task_ids"][0]

        plan = await self.client.post(self.url + "/plan", json={"init_data": self.token})
        self.assertEqual(plan.status_code, 200, plan.text)
        steps = [step for day in plan.json()["days"] for step in day["steps"]]
        self.assertTrue(any(step["task_id"] == task_id for step in steps), plan.text)
        evidence = await self.client.get(f"/api/tasks/{task_id}/evidence")
        self.assertEqual(evidence.status_code, 200, evidence.text)
        self.assertEqual(evidence.json()["quote"], self.quote)

        pack = StudyPack(
            title="Геометрия",
            summary="Синтетический учебный материал.",
            slides=[{"title": "Пример", "bullets": ["Повторите понятия"]}],
            drills=[
                {
                    "id": "q1",
                    "question": "Сколько будет 2 + 2?",
                    "options": ["3", "4"],
                    "answer_index": 1,
                    "explanation": "2 + 2 = 4",
                }
            ],
        )
        with db(write=True) as c:
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "study", time.time() + 3600),
            )
        queued = await self.client.post(
            self.url + "/study/pack/generate",
            json={
                "init_data": self.token,
                "task_id": task_id,
                "request_id": "journey-study",
                "confirm_generation": True,
            },
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        job_id = queued.json()["job_id"]
        job_body = {"init_data": self.token, "job_id": job_id}
        pending = await self.client.post(self.url + "/study/pack/job", json=job_body)
        self.assertEqual(pending.json()["status"], "pending")
        from app.worker import run_once

        with (
            patch("app.knowledge.retrieve", AsyncMock(return_value={"items": []})),
            patch("app.service.ai.generate", AsyncMock(return_value=pack)) as model,
        ):
            self.assertTrue(await run_once(lane="compute"))
        self.assertEqual(model.await_args.args[4]["primary_evidence"]["quote"], self.quote)
        completed = await self.client.post(self.url + "/study/pack/job", json=job_body)
        self.assertEqual(completed.json()["status"], "completed", completed.text)
        station = await self.client.post(
            self.url + "/study/pack", json={"init_data": self.token, "task_id": task_id}
        )
        self.assertEqual(station.status_code, 200, station.text)
        self.assertEqual(station.json()["status"], "ready")
        self.assertNotIn("answer_index", station.json()["content"]["drills"][0])
        answer = await self.client.post(
            self.url + "/study/pack/answer",
            json={
                "init_data": self.token,
                "task_id": task_id,
                "expected_resource": station.json()["resource_id"],
                "question_id": "q1",
                "answer_index": 1,
                "request_id": "journey-answer",
            },
        )
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertTrue(answer.json()["correct"])

        state = await self.client.post(self.url + "/data", json={"init_data": self.token})
        revoked = await self.client.post(
            self.url + "/document/permission",
            json={
                "init_data": self.token,
                "document_id": document,
                "expected_revision": state.json()["revision"],
                "ai_allowed": False,
            },
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual((await self.client.get(f"/api/tasks/{task_id}/evidence")).status_code, 403)
        station = await self.client.post(
            self.url + "/study/pack", json={"init_data": self.token, "task_id": task_id}
        )
        self.assertEqual(station.status_code, 403, station.text)
        with patch("app.continuation_agent.ai.generate", AsyncMock()) as model:
            blocked = await self.client.post(
                self.url + "/document/extract", json={**body, "request_id": "after-revoke"}
            )
        self.assertEqual(blocked.status_code, 403, blocked.text)
        model.assert_not_awaited()

    async def test_missing_fields_require_correction_before_planning(self):
        quote = "Пропорции: решить задачу 17. Срок сдачи и длительность не указаны."
        reply = AgentReply(
            reply="Уточните срок и длительность",
            actions=[
                {
                    "tool": "create_task",
                    "task": {"title": "Пропорции: задача 17"},
                    "evidence": quote,
                    "uncertain_fields": ["deadline", "duration_minutes"],
                }
            ],
        )
        with db(write=True) as c:
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "extraction", time.time() + 3600),
            )
        with patch("app.continuation_agent.ai.generate", AsyncMock(return_value=reply)):
            uploaded = await self.client.post(
                self.url + "/document/upload",
                data={"init_data": self.token, "index_document": "false"},
                files={"file": ("incomplete.txt", quote.encode(), "text/plain")},
            )
            self.assertEqual(uploaded.status_code, 201, uploaded.text)
            extracted = await self.client.post(
                self.url + "/document/extract",
                json={
                    "init_data": self.token,
                    "document_id": uploaded.json()["id"],
                    "request_id": "incomplete",
                },
            )
        self.assertEqual(extracted.status_code, 200, extracted.text)
        proposal_id = extracted.json()["proposal_id"]
        listed = await self.client.post(self.url + "/proposals", json={"init_data": self.token})
        proposal = next(
            item for item in listed.json()["items"] if item["proposal_id"] == proposal_id
        )
        self.assertEqual(set(proposal["issues"][0]), {"deadline", "duration_minutes"})
        apply = {
            "init_data": self.token,
            "proposal_id": proposal_id,
            "expected_version": proposal["version"],
            "indices": [0],
            "review_token": proposal["review_tokens"][0],
        }
        denied = await self.client.post(self.url + "/proposal/apply", json=apply)
        self.assertEqual(denied.status_code, 422, denied.text)
        self.assertEqual((await self.client.get("/api/tasks")).json(), [])
        edited = await self.client.post(
            self.url + "/proposal/edit",
            json={
                "init_data": self.token,
                "proposal_id": proposal_id,
                "expected_version": proposal["version"],
                "index": 0,
                "deadline": self.deadline.isoformat(),
                "duration_minutes": 30,
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["issues"], [[]])
        stale = await self.client.post(self.url + "/proposal/apply", json=apply)
        self.assertEqual(stale.status_code, 409, stale.text)
        apply.update(
            expected_version=edited.json()["version"],
            review_token=edited.json()["review_tokens"][0],
        )
        result = await self.client.post(self.url + "/proposal/apply", json=apply)
        self.assertEqual(result.status_code, 200, result.text)
        task_id = result.json()["task_ids"][0]
        evidence = await self.client.get(f"/api/tasks/{task_id}/evidence")
        self.assertEqual(evidence.status_code, 200, evidence.text)
        self.assertEqual(evidence.json()["quote"], quote)
        self.assertEqual(set(evidence.json()["corrected_fields"]), {"deadline", "duration_minutes"})
        plan = await self.client.post(self.url + "/plan", json={"init_data": self.token})
        self.assertEqual(plan.status_code, 200, plan.text)
        self.assertTrue(
            any(step["task_id"] == task_id for day in plan.json()["days"] for step in day["steps"]),
            plan.text,
        )
