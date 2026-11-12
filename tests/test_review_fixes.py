import hashlib
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx

from app.db import db
from app.main import app
from app.models import AgentReply, Chat, Schedule
from app.planner import make_plan


class PlannerSessions(unittest.TestCase):
    def test_fragmented_capacity_and_more_than_four_tasks(self):
        schedule = Schedule(
            available_windows=[{"weekday": 0, "start": "16:00", "end": "18:00"}],
            blocked_windows=[{"weekday": 0, "start": "16:30", "end": "17:00"}],
        )
        now = datetime(2030, 1, 7, 7, tzinfo=timezone.utc)
        task = {
            "id": "large",
            "title": "Project",
            "minutes": 90,
            "deadline": "2030-01-08T12:00:00Z",
        }
        result = make_plan(schedule, [task], date(2030, 1, 7), now=now)
        self.assertEqual([s["duration_minutes"] for s in result["steps"]], [30, 45, 15])
        self.assertEqual(result["unscheduled"], [])
        result = make_plan(
            schedule,
            [{**task, "id": str(i), "minutes": 5} for i in range(5)],
            date(2030, 1, 7),
            now=now,
        )
        self.assertEqual(len(result["steps"]), 5)

    def test_not_before_keeps_earlier_capacity_for_another_task(self):
        schedule = Schedule(available_windows=[{"weekday": 0, "start": "16:00", "end": "18:00"}])
        tasks = [
            {
                "id": "later",
                "title": "Later",
                "minutes": 30,
                "not_before": "2030-01-07T12:00:00Z",
                "deadline": "2030-01-07T13:00:00Z",
            },
            {"id": "early", "title": "Early", "minutes": 60, "deadline": "2030-01-08T13:00:00Z"},
        ]
        result = make_plan(
            schedule, tasks, date(2030, 1, 7), now=datetime(2030, 1, 7, 7, tzinfo=timezone.utc)
        )
        self.assertEqual(sum(s["duration_minutes"] for s in result["steps"]), 90)
        self.assertEqual(result["steps"][0]["task_id"], "early")
        for first, second in zip(result["steps"], result["steps"][1:], strict=False):
            self.assertLessEqual(first["end"], second["start"])


class ReviewFlow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.other = str(uuid4()), str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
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
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def test_saved_days_and_week_share_remaining_minutes(self):
        await self.client.put(
            "/api/timetable",
            json={
                "available_windows": [
                    {"weekday": i, "start": "16:00", "end": "17:00"} for i in range(7)
                ]
            },
        )
        await self.client.post(
            "/api/tasks",
            json={
                "title": "Project",
                "duration_minutes": 150,
                "deadline": "2030-01-10T18:00:00+05:00",
            },
        )
        total = 0
        for day in ("2030-01-07", "2030-01-08", "2030-01-09", "2030-01-10"):
            preview = (await self.client.get("/api/plan/today?plan_date=" + day)).json()
            saved = await self.client.post(
                "/api/plan/save",
                json={
                    "plan_date": day,
                    "expected_version": 0,
                    "expected_revision": preview["revision"],
                },
            )
            self.assertEqual(saved.status_code, 200, saved.text)
            total += sum(s["duration_minutes"] for s in saved.json()["steps"])
        self.assertEqual(total, 150)
        week = (await self.client.get("/api/plan/today?view=week&plan_date=2030-01-07")).json()
        self.assertEqual(
            sum(s["duration_minutes"] for day in week["days"] for s in day["steps"]), 150
        )
        rebuilt = await self.client.post(
            "/api/plan/save",
            json={
                "plan_date": "2030-01-07",
                "expected_version": 1,
                "expected_revision": preview["revision"],
            },
        )
        self.assertEqual(sum(s["duration_minutes"] for s in rebuilt.json()["steps"]), 60)

    async def document(self):
        ident, source = str(uuid4()), str(uuid4())
        self.quote = "Алгебра: решить задачи 1–5 к 2030-01-10, 30 минут."
        with db() as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)", (source, self.user, "telegram", '["77"]')
            )
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, self.user, '["77"]'))
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    "study.txt",
                    "txt",
                    json.dumps({"pages": [{"title": "Text", "blocks": [{"text": self.quote}]}]}),
                    self.quote,
                ),
            )
            c.execute(
                "INSERT INTO document_policy VALUES(?,?,1,?,?)", (self.user, ident, source, "77")
            )
        return ident

    async def test_missing_fields_correction_and_source_lineage(self):
        from app.agent import chat

        document = await self.document()
        reply = AgentReply(
            reply="Уточните срок и длительность",
            actions=[{"tool": "create_task", "task": {"title": "Алгебра"}, "evidence": self.quote}],
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=reply)):
            result = await chat(
                self.user, Chat(text="Извлеки", request_id="doc"), document_id=document
            )
        ident = result["proposal_id"]
        self.assertEqual(
            (await self.client.post(f"/api/agent/proposals/{ident}/apply")).status_code, 422
        )
        corrected = await self.client.patch(
            f"/api/agent/proposals/{ident}/actions/0",
            json={
                "expected_version": 0,
                "duration_minutes": 40,
                "deadline": "2030-01-10T10:00:00Z",
            },
        )
        self.assertEqual(corrected.status_code, 200, corrected.text)
        self.assertEqual(corrected.json()["issues"], [[]])
        self.assertEqual(
            (
                await self.client.patch(
                    f"/api/agent/proposals/{ident}/actions/0",
                    json={"expected_version": 0, "duration_minutes": 20},
                )
            ).status_code,
            409,
        )
        applied = await self.client.post(f"/api/agent/proposals/{ident}/apply")
        self.assertEqual(applied.status_code, 200, applied.text)
        task = applied.json()["task_ids"][0]
        self.assertEqual(
            (await self.client.post(f"/api/agent/proposals/{ident}/apply")).json()["task_ids"],
            [task],
        )
        evidence = (await self.client.get(f"/api/tasks/{task}/evidence")).json()
        self.assertEqual(evidence["quote"], self.quote)
        self.assertEqual(evidence["locator"], "Text, блок 1")
        self.assertEqual(evidence["corrected_fields"], ["deadline", "duration_minutes"])
        for method, path, body in [
            ("GET", f"/api/tasks/{task}/evidence", None),
            (
                "PATCH",
                f"/api/agent/proposals/{ident}/actions/0",
                {"expected_version": 1, "duration_minutes": 10},
            ),
        ]:
            response = await self.client.request(
                method, path, json=body, headers={"Authorization": "Bearer " + self.other}
            )
            self.assertEqual(response.status_code, 404)

    async def test_fabricated_quote_rejected(self):
        from fastapi import HTTPException

        from app.agent import chat

        document = await self.document()
        reply = AgentReply(
            reply="Found",
            actions=[
                {
                    "tool": "create_task",
                    "task": {"title": "Алгебра"},
                    "evidence": "Несуществующая цитата",
                }
            ],
        )
        with (
            patch("app.agent.ai.generate", AsyncMock(return_value=reply)),
            self.assertRaises(HTTPException) as caught,
        ):
            await chat(self.user, Chat(text="Извлеки", request_id="fake"), document_id=document)
        self.assertEqual(caught.exception.status_code, 502)
        with db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM proposals").fetchone()[0], 0)

    async def test_history_tracks_user_and_assistant_in_chronological_order(self):
        from app.agent import chat

        captured = []

        async def model(*args, **kwargs):
            captured.append(args[4]["history"])
            return AgentReply(reply="answer " + str(len(captured)))

        with patch("app.agent.ai.generate", side_effect=model):
            for i in range(7):
                with patch("app.agent.uuid4", return_value=f"{99 - i:032x}"):
                    await chat(self.user, Chat(text="question " + str(i + 1), request_id=str(i)))
        self.assertEqual(
            captured[-1],
            [{"user": "question " + str(i), "assistant": "answer " + str(i)} for i in range(2, 7)],
        )

    async def test_revoked_or_deleted_source_does_not_return_through_task_or_history_context(self):
        from app.agent import apply_proposal, chat

        document = await self.document()
        reply = AgentReply(
            reply=self.quote,
            actions=[
                {
                    "tool": "create_task",
                    "task": {
                        "title": "PRIVATE-ALGEBRA",
                        "duration_minutes": 30,
                        "deadline": "2030-01-10T10:00:00Z",
                    },
                    "evidence": self.quote,
                }
            ],
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=reply)):
            proposal = await chat(
                self.user, Chat(text="Разбери", request_id="private-doc"), document_id=document
            )
        apply_proposal(self.user, proposal["proposal_id"])
        with patch(
            "app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Uses source"))
        ):
            await chat(self.user, Chat(text="Обсудим задачи", request_id="derived"))
        await self.client.put(f"/api/documents/{document}/permissions", json={"ai_allowed": False})
        for state in ("revoked", "deleted"):
            if state == "deleted":
                await self.client.delete(f"/api/documents/{document}")
            with patch(
                "app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="OK"))
            ) as model:
                await chat(self.user, Chat(text="План", request_id=state))
                context = json.dumps(model.call_args.args[4], ensure_ascii=False)
                self.assertNotIn("PRIVATE-ALGEBRA", context)
                self.assertNotIn(self.quote, context)

    async def test_new_worker_rebuilds_legacy_plan_even_after_old_worker_refreshed_it(self):
        from app.worker import loop

        await self.client.put(
            "/api/timetable",
            json={"available_windows": [{"weekday": 0, "start": "16:00", "end": "18:00"}]},
        )
        await self.client.post(
            "/api/tasks",
            json={"title": "Study", "duration_minutes": 30, "deadline": "2030-01-08T10:00:00Z"},
        )
        preview = (await self.client.get("/api/plan/today?plan_date=2030-01-07")).json()
        saved = (
            await self.client.post(
                "/api/plan/save",
                json={
                    "plan_date": "2030-01-07",
                    "expected_version": 0,
                    "expected_revision": preview["revision"],
                },
            )
        ).json()
        saved.pop("engine_version")
        with db(write=True) as c:
            c.execute("UPDATE plans SET content=? WHERE user_id=?", (json.dumps(saved), self.user))
        self.assertTrue((await self.client.get("/api/plan/saved/2030-01-07")).json()["stale"])
        await loop(once=True)
        current = (await self.client.get("/api/plan/saved/2030-01-07")).json()
        self.assertEqual(current["engine_version"], 2)
        self.assertFalse(current["stale"])
