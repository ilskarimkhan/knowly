import hashlib
import io
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from docx import Document

from app.ai import ai
from app.db import db
from app.main import app
from app.worker import run_once


class AgentDocuments(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_FILE_ROOT": self.tmp.name + "/files",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_STORAGE": "local",
                "GROQ_API_KEY": "private-ai-key",
                "GROQ_MODEL": "test-model",
                "KNOWLY_PARSER_SANDBOX": "limits",
                "KNOWLY_TELEGRAM_TYPING": "0",
            },
            clear=True,
        )
        self.env.start()
        with db() as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            for purpose in ("chat", "extraction"):
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                    (self.user, "groq", purpose, time.time() + 3600),
                )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )
        self.source = (
            await self.client.post(
                "/api/sources", json={"platform": "telegram", "allowed_channels": []}
            )
        ).json()["id"]
        self.secret = "w" * 32
        await self.client.put(
            f"/api/sources/{self.source}/credentials",
            json={"bot_token": "123:private-bot-token", "webhook_secret": self.secret},
        )
        link = (await self.client.post(f"/api/sources/{self.source}/link-code")).json()["command"]
        await self.hook(1, text=link)
        document = Document()
        self.deadline = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
        for title, minutes in (("Алгебра", 30), ("Биология", 25), ("История", 40)):
            document.add_paragraph(
                f"{title}: выполнить за {minutes} минут, дедлайн {self.deadline}."
            )
        output = io.BytesIO()
        document.save(output)
        self.file = output.getvalue()
        self.sent = AsyncMock(return_value={"status": "sent"})
        self.send_patch = patch("app.connectors.send_reply", self.sent)
        self.send_patch.start()
        self.old_transport = ai.transport
        self.ai_calls = []

        def model(request):
            body = json.loads(request.content)
            context = json.loads(body["messages"][1]["content"])
            self.ai_calls.append(context)
            self.assertIn("Алгебра", context["document"]["text"])
            actions = [
                {
                    "tool": "create_task",
                    "task": {"title": name, "duration_minutes": minutes, "deadline": self.deadline},
                    "evidence": f"{name}: выполнить за {minutes} минут, дедлайн {self.deadline}.",
                }
                for name, minutes in (("Алгебра", 30), ("Биология", 25), ("История", 40))
            ]
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "reply": "Найдены три задания. Подтверждаете?",
                                        "actions": actions,
                                    }
                                )
                            }
                        }
                    ]
                },
            )

        ai.transport = httpx.MockTransport(model)
        await self.drain()  # Welcome/menu queued by private binding.
        self.sent.reset_mock()

    async def asyncTearDown(self):
        ai.transport = self.old_transport
        self.send_patch.stop()
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def hook(self, event, text=None, file=False):
        message = {
            "message_id": event,
            "date": int(time.time()),
            "chat": {"id": 77, "type": "private"},
            "from": {"id": 77},
        }
        if text:
            message["text"] = text
        if file:
            message["document"] = {"file_id": "private-file", "file_name": "study.docx"}
        response = await self.client.post(
            f"/hooks/telegram/{self.source}",
            headers={"X-Telegram-Bot-Api-Secret-Token": self.secret},
            json={"update_id": event, "message": message},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def drain(self):
        with patch("app.connectors.download_attachment", AsyncMock(return_value=self.file)):
            for _ in range(12):
                if not await run_once():
                    return
        self.fail("Worker queue did not drain")

    async def test_webhook_office_parse_three_proposals_and_explicit_apply(self):
        await self.hook(2, file=True)
        await self.drain()
        self.assertEqual(len(self.ai_calls), 1)
        self.assertEqual((await self.client.get("/api/tasks")).json(), [])
        replies = [call.args[3] for call in self.sent.call_args_list]
        self.assertIn("Файл получен", replies[0])
        self.assertIn("Биология", replies[-1])
        with db() as c:
            proposal = c.execute("SELECT id FROM proposals").fetchone()["id"]
        buttons = self.sent.call_args.kwargs["reply_markup"]["inline_keyboard"]
        actions = [item["callback_data"] for row in buttons for item in row]
        self.assertIn("k:a:" + proposal, actions)
        self.assertIn("k:c:" + proposal, actions)
        with (
            patch("app.connectors.request_json", AsyncMock(return_value={"ok": True})),
            patch("app.connectors.clear_telegram_buttons", AsyncMock()),
        ):
            response = await self.client.post(
                f"/hooks/telegram/{self.source}",
                headers={"X-Telegram-Bot-Api-Secret-Token": self.secret},
                json={
                    "update_id": 3,
                    "callback_query": {
                        "id": str(uuid4()),
                        "from": {"id": 77},
                        "message": {"message_id": 200, "chat": {"id": 77, "type": "private"}},
                        "data": "k:a:" + proposal,
                    },
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            await self.drain()
        self.assertEqual(len((await self.client.get("/api/tasks")).json()), 3)
        await self.hook(2, file=True)
        await self.drain()
        self.assertEqual(len(self.ai_calls), 1)

    async def test_expired_extraction_grant_notifies_without_sending_file_to_ai(self):
        with db(write=True) as c:
            c.execute("DELETE FROM cloud_grants WHERE purpose='extraction'")
        await self.hook(2, file=True)
        await self.drain()
        self.assertEqual(self.ai_calls, [])
        replies = [call.args[3] for call in self.sent.call_args_list]
        self.assertIn("разрешение", replies[-1])
        self.assertNotIn("private-ai-key", "\n".join(replies))
        self.assertEqual((await self.client.get("/api/tasks")).json(), [])

    async def test_bad_document_notifies_without_ai(self):
        self.file = b"not a DOCX"
        await self.hook(2, file=True)
        await self.drain()
        self.assertEqual(self.ai_calls, [])
        self.assertIn("Не удалось", self.sent.call_args_list[-1].args[3])

    async def test_revoked_document_blocks_pending_apply(self):
        await self.hook(2, file=True)
        await self.drain()
        with db() as c:
            proposal = c.execute("SELECT id FROM proposals").fetchone()["id"]
            document = c.execute("SELECT id FROM documents").fetchone()["id"]
        await self.client.put(f"/api/documents/{document}/permissions", json={"ai_allowed": False})
        await self.hook(3, text="/apply " + proposal)
        await self.drain()
        self.assertEqual((await self.client.get("/api/tasks")).json(), [])

    async def test_binding_revoked_during_download_discards_before_ai(self):
        async def revoke(*args):
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET agent_channels='[]' WHERE source_id=?",
                    (self.source,),
                )
            return self.file

        await self.hook(2, file=True)
        self.assertTrue(await run_once())  # Received acknowledgement.
        with patch("app.connectors.download_attachment", revoke):
            self.assertTrue(await run_once())
        self.assertEqual(self.ai_calls, [])
        with db() as c:
            self.assertIsNone(c.execute("SELECT id FROM documents").fetchone())

    async def test_transient_failure_and_final_failure_notify_without_secret_text(self):
        await self.hook(2, file=True)
        with patch(
            "app.documents.parse_async", AsyncMock(side_effect=RuntimeError("PRIVATE-CREDENTIAL"))
        ):
            await self.drain()
            with db(write=True) as c:
                c.execute(
                    "UPDATE jobs SET attempts=4,available_at=0 WHERE kind='attachment' AND status='pending'"
                )
            await self.drain()
        text = "\n".join(call.args[3] for call in self.sent.call_args_list)
        self.assertIn("временная ошибка", text)
        self.assertIn("Обработку завершить не удалось", text)
        self.assertNotIn("PRIVATE-CREDENTIAL", text)

    async def test_document_cannot_propose_completion_of_existing_task(self):
        existing = (
            await self.client.post(
                "/api/tasks",
                json={"title": "Keep this task", "duration_minutes": 30, "deadline": self.deadline},
            )
        ).json()["id"]

        def unsafe_model(request):
            reply = {
                "reply": "Complete it?",
                "actions": [{"tool": "complete_task", "task_id": existing}],
            }
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(reply)}}]}
            )

        ai.transport = httpx.MockTransport(unsafe_model)
        await self.hook(2, file=True)
        await self.drain()
        with db() as c:
            self.assertIsNone(c.execute("SELECT id FROM proposals").fetchone())
            self.assertEqual(
                c.execute(
                    "SELECT status FROM task_details WHERE task_id=?", (existing,)
                ).fetchone()["status"],
                "scheduled",
            )
