"""Source revocation between prompt preparation and inference never reaches HTTP."""

import asyncio
import hashlib
import importlib
import json
import os
import tempfile
import threading
import unittest
from contextlib import ExitStack
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.agent import chat
from app.ai import AI
from app.continuation_agent import extract_next
from app.db import db
from app.models import Chat
from app.service import extract_message

ai_module = importlib.import_module("app.ai")


class InferencePreflight(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.folder.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "GROQ_API_KEY": "test-key",
                "GROQ_MODEL": "test-model",
            },
            clear=True,
        )
        self.env.start()
        self.user, self.source, self.document, self.message = (str(uuid4()) for _ in range(4))
        self.text = "Study algebra exercises 1-5."
        self.calls = []
        self.ai = AI(httpx.MockTransport(self.respond))
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source, self.user, "telegram", '["77"]'),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)", (self.source, self.user, '["77"]')
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            for purpose in ("chat", "extraction"):
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                    (self.user, "groq", purpose, 9999999999),
                )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (
                    self.document,
                    self.user,
                    "study.txt",
                    "txt",
                    json.dumps({"pages": [], "partial": False, "omitted_ranges": []}),
                    self.text,
                ),
            )
            c.execute(
                "INSERT INTO document_policy VALUES(?,?,1,?,?)",
                (self.user, self.document, self.source, "77"),
            )
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (self.message, self.user, self.source, self.message, self.text),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (self.message, self.user, "77", self.message, "2026-10-27T00:00:00Z", "agent"),
            )

    async def asyncTearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def respond(self, request):
        self.calls.append(request)
        schema = json.loads(request.content)["response_format"]["json_schema"]["name"]
        result = {"tasks": []} if schema == "Extraction" else {"reply": "ok", "actions": []}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(result)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            },
        )

    async def operation(self, name):
        body = Chat(text=self.text, request_id=str(uuid4()), provider="groq")
        if name == "document_chat":
            return await chat(self.user, body, document_id=self.document)
        if name == "message_chat":
            return await chat(self.user, body, message_id=self.message)
        if name == "continuation":
            return await extract_next(self.user, self.document, body)
        return await extract_message(self.user, self.message, "groq")

    async def interrupted(self, operation, mutate):
        started, release = threading.Event(), threading.Event()
        original = ai_module.reserve_call

        def reserve(*args):
            ident = original(*args)
            started.set()
            release.wait(3)
            return ident

        with ExitStack() as stack:
            for module in ("app.agent", "app.continuation_agent", "app.service"):
                stack.enter_context(patch(module + ".ai", self.ai))
            stack.enter_context(patch.object(ai_module, "reserve_call", reserve))
            task = asyncio.create_task(self.operation(operation))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                mutate()
            finally:
                release.set()
            try:
                result = await asyncio.wait_for(task, 5)
            except HTTPException as error:
                self.assertIn(error.status_code, (403, 409))
            else:
                self.assertEqual(result, {"status": "discarded"})
        self.assertEqual(self.calls, [])
        with db() as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM conversations").fetchone()["n"], 0
            )
            self.assertTrue(
                all(
                    row["status"] == "failed"
                    for row in c.execute("SELECT status FROM ai_usage").fetchall()
                )
            )

    async def test_source_revoked_while_reservation_waits_sends_no_context(self):
        for operation in ("document_chat", "message_chat", "continuation", "message_extract"):
            with self.subTest(operation=operation):
                with db(write=True) as c:
                    c.execute(
                        "UPDATE source_options SET enabled=1 WHERE source_id=?", (self.source,)
                    )

                def revoke():
                    with db(write=True) as c:
                        c.execute(
                            "UPDATE source_options SET enabled=0 WHERE source_id=?", (self.source,)
                        )

                await self.interrupted(operation, revoke)

    async def test_changed_snapshot_while_reservation_waits_sends_no_context(self):
        for operation in ("document_chat", "message_chat", "continuation", "message_extract"):
            with self.subTest(operation=operation):
                with db(write=True) as c:
                    c.execute("UPDATE documents SET text=? WHERE id=?", (self.text, self.document))
                    c.execute("UPDATE messages SET text=? WHERE id=?", (self.text, self.message))

                def change():
                    with db(write=True) as c:
                        c.execute(
                            "UPDATE documents SET text='Changed document' WHERE id=?",
                            (self.document,),
                        )
                        c.execute(
                            "UPDATE messages SET text='Changed message' WHERE id=?", (self.message,)
                        )

                await self.interrupted(operation, change)

    async def test_authorized_context_still_reaches_provider(self):
        with ExitStack() as stack:
            for module in ("app.agent", "app.continuation_agent", "app.service"):
                stack.enter_context(patch(module + ".ai", self.ai))
            for operation in ("document_chat", "message_chat", "continuation", "message_extract"):
                await self.operation(operation)
        self.assertEqual(len(self.calls), 4)
