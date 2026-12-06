import hashlib
import hmac
import json
import os
import tempfile
import unittest
from datetime import date
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.ai import AI
from app.db import db
from app.documents import export_pack, inspect_file, parse_isolated
from app.main import app
from app.models import Action, AgentReply, Drill, ExtractedTask, Extraction, Slide, StudyPack
from app.worker import claim, run_once


class Platform(unittest.IsolatedAsyncioTestCase):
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

    async def source(self, platform="telegram"):
        r = await self.client.post(
            "/api/sources", json={"platform": platform, "allowed_channels": ["school"]}
        )
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    async def task(self, title="Physics"):
        r = await self.client.post(
            "/api/tasks",
            json={"title": title, "duration_minutes": 30, "deadline": "2030-01-10T20:00:00+05:00"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    async def test_plan_versions_and_changes(self):
        day = date(2030, 1, 7)
        await self.client.put(
            "/api/timetable",
            json={
                "available_windows": [{"weekday": day.weekday(), "start": "16:00", "end": "18:00"}],
                "blocked_windows": [{"weekday": day.weekday(), "start": "16:00", "end": "17:00"}],
            },
        )
        task = await self.task()
        p = (await self.client.get("/api/plan/today?plan_date=2030-01-07")).json()
        self.assertEqual(p["steps"][0]["start"], "2030-01-07T12:00:00+00:00")
        body = {"plan_date": str(day), "expected_version": 0, "expected_revision": p["revision"]}
        saved = await self.client.post("/api/plan/save", json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual((await self.client.post("/api/plan/save", json=body)).status_code, 409)
        await self.client.patch(f"/api/tasks/{task}/status", json={"status": "completed"})
        self.assertTrue((await self.client.get("/api/plan/saved/2030-01-07")).json()["stale"])
        self.assertEqual(
            (await self.client.get("/api/plan/today?plan_date=2030-01-07")).json()["steps"], []
        )
        self.assertEqual(len((await self.client.get("/api/changes")).json()["items"]), 3)

    async def test_agent_atomicity_and_revision_conflict(self):
        task = await self.task()
        proposal = AgentReply(
            reply="Сократить?",
            actions=[Action(tool="resize_task", task_id=task, duration_minutes=20)],
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=proposal)):
            r = await self.client.post(
                "/api/agent/chat", json={"text": "Сократи", "request_id": "1"}
            )
            self.assertEqual(r.status_code, 200, r.text)
            pid = r.json()["proposal_id"]
            again = await self.client.post(
                "/api/agent/chat", json={"text": "Сократи", "request_id": "1"}
            )
            self.assertEqual(r.json(), again.json())
        await self.task("Math")
        self.assertEqual(
            (await self.client.post(f"/api/agent/proposals/{pid}/apply")).status_code, 409
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=proposal)):
            pid = (
                await self.client.post(
                    "/api/agent/chat", json={"text": "Сократи", "request_id": "2"}
                )
            ).json()["proposal_id"]
        self.assertEqual(
            (await self.client.post(f"/api/agent/proposals/{pid}/apply")).status_code, 200
        )
        self.assertEqual(
            (await self.client.post(f"/api/agent/proposals/{pid}/apply")).status_code, 200
        )
        with db() as c:
            self.assertEqual(
                c.execute("SELECT minutes FROM tasks WHERE id=?", (task,)).fetchone()["minutes"], 20
            )
        r = await self.client.post(
            f"/api/agent/proposals/{pid}/apply", headers={"Authorization": "Bearer " + self.other}
        )
        self.assertEqual(r.status_code, 404)

    async def test_worker_extraction_review_and_dedupe(self):
        source = await self.source()
        text = "Physics test 2030-01-10, 30 minutes"
        r = await self.client.post(
            f"/api/sources/{source}/messages",
            json={"event_id": "1", "channel_id": "school", "text": text},
        )
        self.assertEqual(r.status_code, 200, r.text)
        result = Extraction(
            tasks=[
                ExtractedTask(
                    title="Physics",
                    duration_minutes=30,
                    deadline="2030-01-10T20:00:00Z",
                    confidence=0.9,
                    evidence=text,
                )
            ]
        )
        with patch("app.service.ai.generate", AsyncMock(return_value=result)):
            self.assertTrue(await run_once())
        job = (await self.client.get("/api/jobs/" + r.json()["job_id"])).json()
        self.assertEqual(job["status"], "completed", job)
        tasks = (await self.client.get("/api/tasks")).json()
        self.assertEqual(tasks[0]["status"], "needs_review")
        repeat = await self.client.post(
            f"/api/sources/{source}/messages",
            json={"event_id": "1", "channel_id": "school", "text": text},
        )
        self.assertEqual(repeat.json()["status"], "duplicate")
        self.assertIsNone(claim())

    async def test_webhook_binding_and_signature(self):
        source = await self.source()
        cred = {"bot_token": "123:abc12345", "webhook_secret": "s" * 32}
        r = await self.client.put(f"/api/sources/{source}/credentials", json=cred)
        self.assertEqual(r.status_code, 200, r.text)
        code = (await self.client.post(f"/api/sources/{source}/link-code")).json()["code"]
        payload = {
            "update_id": 1,
            "message": {
                "message_id": 1,
                "date": 1700000000,
                "from": {"id": 123, "is_bot": False},
                "chat": {"id": 123, "type": "private"},
                "text": "/start " + code,
            },
        }
        url = f"/hooks/telegram/{source}"
        self.assertEqual((await self.client.post(url, json=payload)).status_code, 401)
        r = await self.client.post(
            url, json=payload, headers={"x-telegram-bot-api-secret-token": "s" * 32}
        )
        self.assertEqual(r.json()["results"][0]["status"], "linked", r.text)
        payload["update_id"] = 2
        payload["message"]["text"] = "Мой план"
        r = await self.client.post(
            url, json=payload, headers={"x-telegram-bot-api-secret-token": "s" * 32}
        )
        self.assertEqual(r.json()["results"][0]["status"], "accepted")
        with db() as c:
            self.assertIsNotNone(c.execute("SELECT id FROM jobs WHERE kind='chat'").fetchone())
            self.assertNotIn(
                "123:abc12345",
                c.execute("SELECT ciphertext FROM source_secrets").fetchone()["ciphertext"],
            )
        whatsapp = await self.source("whatsapp")
        wc = {
            "access_token": "test",
            "phone_number_id": "phone",
            "app_secret": "secret",
            "verify_token": "v" * 32,
        }
        await self.client.put(f"/api/sources/{whatsapp}/credentials", json=wc)
        raw = json.dumps({"entry": []}).encode()
        sig = "sha256=" + hmac.new(b"secret", raw, hashlib.sha256).hexdigest()
        self.assertEqual(
            (
                await self.client.post(
                    f"/hooks/whatsapp/{whatsapp}", content=raw, headers={"x-hub-signature-256": sig}
                )
            ).status_code,
            200,
        )
        self.assertEqual(
            (await self.client.post(f"/hooks/whatsapp/{whatsapp}", content=raw)).status_code, 401
        )

    async def test_ai_adapters_validate_outputs(self):
        import time

        with db(write=True) as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "hybrid", "adult", "KZ"),
            )
            for provider in ("groq", "gemini"):
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                    (self.user, provider, "chat", time.time() + 60),
                )
        for provider in ("groq", "gemini"):

            def mock(request, provider=provider):
                data = json.loads(request.content)
                if provider == "groq":
                    self.assertEqual(data["response_format"]["type"], "json_schema")
                text = AgentReply(reply="Hello").model_dump_json()
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": text}}]}
                    if provider == "groq"
                    else {"candidates": [{"content": {"parts": [{"text": text}]}}]},
                )

            result = await AI(httpx.MockTransport(mock)).generate(
                self.user, provider, AgentReply, "system", {}
            )
            self.assertEqual(result.reply, "Hello")
        with self.assertRaises(HTTPException):
            await AI(
                httpx.MockTransport(
                    lambda r: httpx.Response(
                        200, json={"choices": [{"message": {"content": '{"reply":3}'}}]}
                    )
                )
            ).generate(self.user, "groq", AgentReply, "system", {})

    async def test_documents_and_study_answers(self):
        pack = StudyPack(
            title="Physics",
            summary="Force and mass",
            slides=[Slide(title="Newton", bullets=["F=ma"])],
            drills=[
                Drill(
                    id="1", question="2+2?", options=["3", "4"], answer_index=1, explanation="Four"
                )
            ],
        )
        for ext in ("docx", "pptx"):
            data = export_pack(pack, ext)
            parsed = parse_isolated("file." + ext, data)
            self.assertIn("F=ma", parsed["text"])

        # Test through HTTP; no public Office viewer or signed URL is needed.
        r = await self.client.post(
            "/api/documents", files={"file": ("study.docx", export_pack(pack, "docx"))}
        )
        self.assertEqual(r.status_code, 201, r.text)
        document = r.json()["id"]
        self.assertEqual(
            (await self.client.get(f"/api/documents/{document}/preview")).status_code, 200
        )
        self.assertEqual(
            (
                await self.client.get(
                    f"/api/documents/{document}/preview",
                    headers={"Authorization": "Bearer " + self.other},
                )
            ).status_code,
            404,
        )
        task = await self.task()
        with db() as c:
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (resource := str(uuid4()), self.user, task, pack.model_dump_json()),
            )
            from app.provenance import add_origins, origins_for

            add_origins(c, self.user, "resource", resource, origins_for(c, self.user, "task", task))
        r = (await self.client.get("/api/study-station/" + task)).json()
        self.assertNotIn("answer_index", r["content"]["drills"][0])
        r = await self.client.post(
            f"/api/study-station/{task}/submit-drill",
            json={"question_id": "1", "answer_index": 1, "request_id": "answer1"},
        )
        self.assertTrue(r.json()["correct"])
        # Malformed archive must fail before parsing.
        with self.assertRaises(HTTPException):
            inspect_file("bad.docx", b"hello")

    async def test_watcher_rebuilds_stale_plan(self):
        from app.watch import tick

        task = await self.task()
        await self.client.put(
            "/api/timetable",
            json={"available_windows": [{"weekday": 0, "start": "16:00", "end": "18:00"}]},
        )
        p = (await self.client.get("/api/plan/today?plan_date=2030-01-07")).json()
        await self.client.post(
            "/api/plan/save",
            json={
                "plan_date": "2030-01-07",
                "expected_revision": p["revision"],
                "expected_version": 0,
            },
        )
        await self.client.patch(f"/api/tasks/{task}/status", json={"status": "completed"})
        tick()
        self.assertTrue(await run_once())
        p = (await self.client.get("/api/plan/saved/2030-01-07")).json()
        self.assertFalse(p["stale"])
        self.assertEqual(p["version"], 2)
        self.assertEqual(p["steps"], [])

    async def test_reply_leases_do_not_repeat_unknown_delivery(self):
        from app.service import enqueue

        with db(write=True) as c:
            job = enqueue(c, self.user, "reply", {}, "delivery-test")
            c.execute("UPDATE jobs SET status='running',lease_until=0 WHERE id=?", (job,))
        self.assertIsNone(claim())
        with db() as c:
            self.assertEqual(
                c.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()["status"],
                "delivery_unknown",
            )

    async def test_attachment_ingestion_and_source_revocation(self):
        from app.models import Attachment, Message
        from app.service import ingest_message, process_attachment

        source = await self.source()
        cred = {"bot_token": "123:abc12345", "webhook_secret": "s" * 32}
        await self.client.put(f"/api/sources/{source}/credentials", json=cred)
        body = Message(
            event_id="file1",
            channel_id="school",
            text="Study this",
            attachments=[Attachment(file_id="telegram-file", filename="class.txt")],
        )
        ingested = ingest_message(source, body, self.user)
        with db() as c:
            row = c.execute("SELECT * FROM jobs WHERE id=?", (ingested["job_id"],)).fetchone()
            self.assertEqual(row["kind"], "attachment")
            payload = json.loads(row["payload"])

        with patch(
            "app.connectors.download_attachment",
            AsyncMock(return_value=b"Force equals mass times acceleration"),
        ):
            result = await process_attachment(self.user, payload)
        self.assertIn("document_id", result)
        await self.client.put(f"/api/sources/{source}", json={"allowed_channels": []})
        with patch("app.service.ai.generate", AsyncMock()) as remote:
            from app.service import extract_message

            result = await extract_message(self.user, ingested["id"])
            self.assertEqual(result["status"], "discarded")
            remote.assert_not_called()

    async def test_teams_bot_signature_checks(self):
        import time

        import jwt
        from cryptography.hazmat.primitives.asymmetric import rsa

        from app.connectors import _BOT_KEYS, verify_bot_activity

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        public.update(kid="test", endorsements=["msteams"])
        old = _BOT_KEYS.copy()
        _BOT_KEYS.update(keys=[public], expires=time.time() + 300)
        try:
            credentials = {"client_id": "app", "tenant_id": "tenant"}
            activity = {
                "channelId": "msteams",
                "serviceUrl": "https://smba.trafficmanager.net/emea/",
                "channelData": {"tenant": {"id": "tenant"}},
            }
            token = jwt.encode(
                {
                    "iss": "https://api.botframework.com",
                    "aud": "app",
                    "exp": int(time.time() + 300),
                    "nbf": int(time.time() - 1),
                    "serviceurl": activity["serviceUrl"],
                },
                key,
                algorithm="RS256",
                headers={"kid": "test"},
            )
            await verify_bot_activity("Bearer " + token, activity, credentials)
            activity["serviceUrl"] = "https://attacker.example/"
            with self.assertRaises(HTTPException):
                await verify_bot_activity("Bearer " + token, activity, credentials)
        finally:
            _BOT_KEYS.update(old)

    async def test_agent_invalid_second_action_rolls_back_first(self):
        task = await self.task()
        proposal = AgentReply(
            reply="Изменить?",
            actions=[
                Action(tool="resize_task", task_id=task, duration_minutes=20),
                Action(tool="move_task", task_id=task, not_before="2035-01-01T12:00:00Z"),
            ],
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=proposal)):
            result = (
                await self.client.post(
                    "/api/agent/chat", json={"text": "Измени", "request_id": "atomic"}
                )
            ).json()
        response = await self.client.post(
            "/api/agent/proposals/" + result["proposal_id"] + "/apply"
        )
        self.assertEqual(response.status_code, 422)
        with db() as c:
            self.assertEqual(
                c.execute("SELECT minutes FROM tasks WHERE id=?", (task,)).fetchone()["minutes"], 30
            )
            self.assertEqual(
                c.execute(
                    "SELECT status FROM proposals WHERE id=?", (result["proposal_id"],)
                ).fetchone()["status"],
                "pending",
            )
