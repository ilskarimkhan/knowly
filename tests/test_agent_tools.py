"""Agent search and explicitly confirmed message delivery, using synthetic data."""

import asyncio
import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.agent import chat
from app.db import db
from app.main import app
from app.models import Action, AgentReply, Chat, TaskDraft
from app.outbound import OutboundDeferred
from app.security import encrypt
from app.worker import claim, complete, dispatch, fail, interrupted


class AgentTools(unittest.IsolatedAsyncioTestCase):
    async def test_ordinary_help_question_cannot_create_invented_proposal(self):
        model = AgentReply(
            reply="Чем помочь?",
            actions=[Action(tool="create_task", task=TaskDraft(title="Математика"))],
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=model)):
            result = await chat(
                self.user,
                Chat(text="а ты можешь мне помочь по математике", request_id="help-question"),
            )
        self.assertIsNone(result["proposal_id"])
        self.assertEqual(result["actions"], [])
        with db(read_only=True) as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM proposals").fetchone()["n"], 0)

    def test_specific_help_filter_does_not_block_task_requests(self):
        from app.agent import simple_help_question

        self.assertTrue(simple_help_question("А ты можешь мне помочь по математике?"))
        self.assertFalse(simple_help_question("Можешь мне помочь с созданием задачи?"))
        self.assertFalse(simple_help_question("Помоги добавить задачу по математике"))

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.other, self.source = str(uuid4()), str(uuid4()), str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source, self.user, "telegram", json.dumps(["77", "-100100"])),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)", (self.source, self.user, '["77"]')
            )
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (
                    self.source,
                    self.user,
                    encrypt(json.dumps({"bot_token": "synthetic", "webhook_secret": "synthetic"})),
                ),
            )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("test-" + self.user, 1)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def draft(self, **changes):
        body = {
            "request_id": str(uuid4()),
            "source_id": self.source,
            "channel_id": "-100100",
            "text": "Synthetic message",
        }
        body.update(changes)
        response = await self.client.post("/api/agent/message-drafts", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json(), body

    async def test_confirmation_is_explicit_idempotent_and_audited(self):
        draft, body = await self.draft()
        with db(read_only=True) as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM jobs").fetchone()["n"], 0)
            stored = c.execute(
                "SELECT actions FROM proposals WHERE id=?", (draft["id"],)
            ).fetchone()["actions"]
            self.assertNotIn(body["text"], stored)
        url = "/api/agent/message-drafts/" + draft["id"]
        self.assertEqual(
            (await self.client.post(url + "/confirm", json={"digest": "0" * 64})).status_code, 409
        )
        sent = await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertEqual(sent.json()["delivery"]["status"], "pending")
        self.assertEqual(
            (
                await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
            ).status_code,
            200,
        )
        self.assertEqual(
            (await self.client.post("/api/agent/proposals/" + draft["id"] + "/apply")).status_code,
            409,
        )
        job = claim()
        with patch("app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})) as send:
            result = await dispatch(job)
            self.assertTrue(complete(job, result))
            self.assertEqual(send.await_count, 1)
            self.assertEqual(send.await_args.args[2:4], (body["channel_id"], body["text"]))
        status = (await self.client.get(url)).json()
        self.assertEqual(status["delivery"], {"status": "completed", "result": {"status": "sent"}})
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT payload FROM jobs WHERE id=?", (job["id"],)).fetchone()[
                    "payload"
                ],
                "{}",
            )
        history = (await self.client.get("/api/agent/message-drafts")).json()["items"]
        self.assertEqual(history[0]["id"], draft["id"])
        self.assertEqual(history[0]["delivery"]["status"], "completed")

    async def test_revoked_destination_and_cancellation_prevent_send(self):
        draft, _ = await self.draft()
        url = "/api/agent/message-drafts/" + draft["id"]
        await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.source,))
        job = claim()
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            result = await dispatch(job)
            self.assertEqual(result["status"], "discarded")
            send.assert_not_awaited()
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=1 WHERE source_id=?", (self.source,))
        second, _ = await self.draft()
        path = "/api/agent/message-drafts/" + second["id"]
        await self.client.post(path + "/confirm", json={"digest": second["digest"]})
        self.assertEqual((await self.client.post(path + "/cancel")).json()["status"], "cancelled")
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT payload FROM jobs WHERE dedupe_key=?",
                    ("agent-message:" + second["id"],),
                ).fetchone()["payload"],
                "{}",
            )
        self.assertEqual(
            (
                await self.client.post(path + "/confirm", json={"digest": second["digest"]})
            ).status_code,
            409,
        )

    async def test_unknown_delivery_is_not_automatically_retried(self):
        draft, _ = await self.draft()
        url = "/api/agent/message-drafts/" + draft["id"]
        await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
        job = claim()
        with (
            patch(
                "app.connectors.send_reply", AsyncMock(side_effect=HTTPException(502, "unknown"))
            ),
            self.assertRaises(HTTPException) as caught,
        ):
            await dispatch(job)
        self.assertTrue(fail(job, caught.exception))
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT payload FROM jobs WHERE id=?", (job["id"],)).fetchone()[
                    "payload"
                ],
                "{}",
            )
        self.assertEqual(
            (await self.client.get(url)).json()["delivery"]["status"], "delivery_unknown"
        )
        self.assertIsNone(claim())

    async def test_compact_delivery_uses_only_the_approved_encrypted_draft(self):
        draft, body = await self.draft()
        url = "/api/agent/message-drafts/" + draft["id"]
        with patch.dict(os.environ, {"KNOWLY_COMPACT_DRAFT_JOBS": "1"}):
            response = await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
            self.assertEqual(response.status_code, 200, response.text)
            response = await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
            self.assertEqual(response.status_code, 200, response.text)
        job = claim()
        self.assertEqual(
            json.loads(job["payload"]),
            {"message_draft_id": draft["id"], "draft_payload_version": 2},
        )
        self.assertNotIn(body["text"], job["payload"])
        self.assertNotIn(body["channel_id"], job["payload"])
        with patch("app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})) as send:
            result = await dispatch(job)
            self.assertEqual(send.await_args.args[2:4], (body["channel_id"], body["text"]))
        self.assertTrue(complete(job, result))
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT payload FROM jobs WHERE id=?", (job["id"],)).fetchone()[
                    "payload"
                ],
                "{}",
            )
            self.assertEqual(c.execute("SELECT count(*) AS n FROM jobs").fetchone()["n"], 1)

    async def test_compact_payload_tampering_is_rejected(self):
        draft, _ = await self.draft()
        with patch.dict(os.environ, {"KNOWLY_COMPACT_DRAFT_JOBS": "1"}):
            await self.client.post(
                "/api/agent/message-drafts/" + draft["id"] + "/confirm",
                json={"digest": draft["digest"]},
            )
        job = claim()
        original = json.loads(job["payload"])
        for payload in (
            {**original, "text": "Unapproved"},
            {**original, "draft_payload_version": 1},
            {**original, "draft_payload_version": 2.0},
        ):
            job["payload"] = json.dumps(payload)
            with patch("app.connectors.send_reply", AsyncMock()) as send:
                self.assertEqual(await dispatch(job), {"status": "discarded"})
                send.assert_not_awaited()

    async def test_deferred_and_stale_leases_preserve_retryable_payload(self):
        draft, body = await self.draft()
        await self.client.post(
            "/api/agent/message-drafts/" + draft["id"] + "/confirm",
            json={"digest": draft["digest"]},
        )
        job = claim()
        self.assertFalse(complete({**job, "lease_token": "wrong"}, {"status": "sent"}))
        self.assertTrue(fail(job, OutboundDeferred(1)))
        with db(read_only=True) as c:
            row = c.execute("SELECT status,payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual(row["status"], "pending")
            self.assertIn(body["text"], row["payload"])
        with db(write=True) as c:
            c.execute("UPDATE jobs SET available_at=0,attempts=4 WHERE id=?", (job["id"],))
        job = claim()
        self.assertTrue(fail(job, OutboundDeferred(1, charge_attempt=True)))
        with db(write=True) as c:
            from app.queueing import retry

            row = c.execute("SELECT status,payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual(row["status"], "failed")
            self.assertIn(body["text"], row["payload"])
            self.assertEqual(retry(c, self.user, job["id"])["status"], "pending")
        job = claim()
        interrupted(job)
        with db(read_only=True) as c:
            row = c.execute("SELECT status,payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual((row["status"], row["payload"]), ("delivery_unknown", "{}"))

    async def test_expired_reply_lease_clears_payload_without_resending(self):
        draft, _ = await self.draft()
        await self.client.post(
            "/api/agent/message-drafts/" + draft["id"] + "/confirm",
            json={"digest": draft["digest"]},
        )
        job = claim()
        with db(write=True) as c:
            c.execute("UPDATE jobs SET lease_until=0 WHERE id=?", (job["id"],))
        self.assertIsNone(claim())
        with db(read_only=True) as c:
            row = c.execute("SELECT status,payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual((row["status"], row["payload"]), ("delivery_unknown", "{}"))

    async def test_concurrent_confirmation_queues_only_one_delivery(self):
        draft, _ = await self.draft()
        url = "/api/agent/message-drafts/" + draft["id"] + "/confirm"
        responses = await asyncio.gather(
            *(self.client.post(url, json={"digest": draft["digest"]}) for _ in range(2))
        )
        self.assertTrue(all(response.status_code == 200 for response in responses))
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM jobs WHERE kind='reply'").fetchone()["n"], 1
            )

    async def test_changed_payload_or_expired_draft_never_reaches_provider(self):
        draft, _ = await self.draft()
        url = "/api/agent/message-drafts/" + draft["id"]
        await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
        job = claim()
        tampered = json.loads(job["payload"])
        tampered["text"] = "Unapproved"
        job["payload"] = json.dumps(tampered)
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual(await dispatch(job), {"status": "discarded"})
            send.assert_not_awaited()
        second, _ = await self.draft()
        with patch("app.agent_message_tools.time.time", return_value=second["expires_at"] + 1):
            self.assertEqual(
                (
                    await self.client.post(
                        "/api/agent/message-drafts/" + second["id"] + "/confirm",
                        json={"digest": second["digest"]},
                    )
                ).status_code,
                409,
            )

    async def test_wrong_owner_forbidden_recipient_and_idempotent_create(self):
        draft, body = await self.draft()
        self.assertEqual(
            (await self.client.post("/api/agent/message-drafts", json=body)).json()["id"],
            draft["id"],
        )
        body["text"] = "Changed"
        self.assertEqual(
            (await self.client.post("/api/agent/message-drafts", json=body)).status_code, 409
        )
        body.update(request_id=str(uuid4()), channel_id="not-allowed")
        self.assertEqual(
            (await self.client.post("/api/agent/message-drafts", json=body)).status_code, 403
        )
        other_headers = {"Authorization": "Bearer " + self.other}
        self.assertEqual(
            (
                await self.client.get(
                    "/api/agent/message-drafts/" + draft["id"], headers=other_headers
                )
            ).status_code,
            404,
        )
        self.assertEqual(
            (
                await self.client.post(
                    "/api/agent/message-drafts/" + draft["id"] + "/confirm",
                    json={"digest": draft["digest"]},
                    headers=other_headers,
                )
            ).status_code,
            404,
        )

    def make_document(self, allowed=True):
        ident, chunk = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (ident, self.user, "Synthetic.txt", "txt", "{}", "алгебра примеры"),
            )
            c.execute(
                "INSERT INTO document_policy VALUES(?,?,?,NULL,NULL)",
                (self.user, ident, int(allowed)),
            )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                (chunk, self.user, ident, 0, "алгебра примеры"),
            )
        return ident, chunk

    async def test_search_is_opt_in_and_revoked_material_is_not_cached_or_sent(self):
        document, _ = self.make_document()
        self.make_document(allowed=False)
        model = AsyncMock(return_value=AgentReply(reply="Пример с источником"))
        with patch("app.agent.ai.generate", model):
            await chat(self.user, Chat(text="алгебра", request_id="ordinary"))
            self.assertNotIn("search_excerpts", model.await_args.args[4])
            result = await chat(
                self.user, Chat(text="алгебра", request_id="search", search_documents=True)
            )
            excerpts = model.await_args.args[4]["search_excerpts"]
            self.assertEqual(len(excerpts), 1)
            self.assertEqual(excerpts[0]["document_id"], document)
            self.assertEqual(result["search_sources"][0]["document_id"], document)
            with db(read_only=True) as c:
                stored = c.execute(
                    "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
                    (self.user, "search"),
                ).fetchone()["response"]
                self.assertNotIn("Пример с источником", stored)
                self.assertNotIn("Synthetic.txt", stored)
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,)
                )
            with self.assertRaises(HTTPException) as error:
                await chat(
                    self.user, Chat(text="алгебра", request_id="search", search_documents=True)
                )
            self.assertEqual(error.exception.status_code, 403)

    async def test_cached_search_rechecks_text_title_coverage_and_permission(self):
        document, chunk = self.make_document()
        body = Chat(text="алгебра", request_id="cache-snapshot", search_documents=True)
        model = AsyncMock(return_value=AgentReply(reply="Ответ"))
        with patch("app.agent.ai.generate", model):
            original = await chat(self.user, body)
            self.assertEqual((await chat(self.user, body))["reply"], original["reply"])
            self.assertEqual(model.await_count, 1)
            for sql, changed, restored in (
                ("UPDATE chunks SET text=? WHERE id=?", "другой текст", "алгебра примеры"),
                ("UPDATE documents SET name=? WHERE id=?", "Новое.txt", "Synthetic.txt"),
                ("UPDATE documents SET preview=? WHERE id=?", '{"partial": true}', "{}"),
            ):
                ident = chunk if "chunks" in sql else document
                with db(write=True) as c:
                    c.execute(sql, (changed, ident))
                with self.assertRaises(HTTPException) as error:
                    await chat(self.user, body)
                self.assertEqual(error.exception.status_code, 409)
                with db(write=True) as c:
                    c.execute(sql, (restored, ident))
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,)
                )
            with self.assertRaises(HTTPException) as error:
                await chat(self.user, body)
            self.assertEqual(error.exception.status_code, 403)
            self.assertEqual(model.await_count, 1)

    async def test_search_reply_snapshot_checked_on_enqueue_and_before_delivery(self):
        from app.models import Message
        from app.outbound import OutputDiscarded, _guards
        from app.service import ingest_message

        document, chunk = self.make_document()
        message = ingest_message(
            self.source,
            Message(event_id="search-event", channel_id="77", text="/find алгебра"),
            self.user,
        )
        job = {
            "id": str(uuid4()),
            "kind": "chat",
            "user_id": self.user,
            "payload": json.dumps({"message_id": message["id"]}),
        }
        with patch("app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Ответ"))):
            self.assertEqual((await dispatch(job))["status"], "reply_queued")
        with db(read_only=True) as c:
            queued = dict(
                c.execute(
                    "SELECT * FROM jobs WHERE user_id=? AND dedupe_key=?",
                    (self.user, "reply:" + message["id"]),
                ).fetchone()
            )
        data = json.loads(queued["payload"])
        self.assertTrue(data["document_search"])
        self.assertEqual(data["search_snapshot"]["sources"][0]["chunk_id"], chunk)
        self.assertNotIn("алгебра примеры", json.dumps(data["search_snapshot"], ensure_ascii=False))
        self.assertIn("Проверьте, что источники подтверждают ответ", data["text"])
        with patch("app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})) as send:
            self.assertEqual((await dispatch(queued))["status"], "sent")
            send.assert_awaited_once()

        async def change_before_wire(*args, **kwargs):
            with db(write=True) as c:
                c.execute("UPDATE chunks SET text=? WHERE id=?", ("изменено", chunk))
            self.assertFalse(_guards.get()[-1]())
            raise OutputDiscarded()

        with patch("app.connectors.send_reply", side_effect=change_before_wire):
            with self.assertRaises(OutputDiscarded):
                await dispatch(queued)
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual((await dispatch(queued))["status"], "discarded")
            send.assert_not_awaited()

        with db(write=True) as c:
            c.execute("UPDATE chunks SET text=? WHERE id=?", ("алгебра примеры", chunk))
        data.pop("search_snapshot")
        queued["payload"] = json.dumps(data)
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual((await dispatch(queued))["status"], "discarded")
            send.assert_not_awaited()

    async def test_search_derived_draft_rechecks_snapshot_through_delivery(self):
        _, chunk = self.make_document()
        with patch("app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Ответ"))):
            await chat(
                self.user, Chat(text="алгебра", request_id="draft-source", search_documents=True)
            )
        draft, body = await self.draft(text="Ответ", conversation_request_id="draft-source")
        url = "/api/agent/message-drafts/" + draft["id"]
        with db(write=True) as c:
            c.execute("UPDATE chunks SET text=? WHERE id=?", ("изменённый материал", chunk))
        self.assertEqual((await self.client.get(url)).status_code, 409)
        self.assertEqual(
            (
                await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
            ).status_code,
            409,
        )
        self.assertEqual(
            (
                await self.client.post(
                    "/api/agent/message-drafts", json={**body, "request_id": str(uuid4())}
                )
            ).status_code,
            409,
        )
        with db(write=True) as c:
            c.execute("UPDATE chunks SET text=? WHERE id=?", ("алгебра примеры", chunk))
        self.assertEqual((await self.client.get(url)).status_code, 200)
        self.assertEqual(
            (
                await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
            ).status_code,
            200,
        )
        job = claim()
        with db(write=True) as c:
            c.execute("UPDATE chunks SET text=? WHERE id=?", ("изменено перед отправкой", chunk))
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual((await dispatch(job))["status"], "discarded")
            send.assert_not_awaited()

    async def test_legacy_search_derived_draft_without_snapshot_fails_closed(self):
        from app.security import decrypt

        self.make_document()
        with patch("app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Ответ"))):
            await chat(
                self.user, Chat(text="алгебра", request_id="legacy-draft", search_documents=True)
            )
        draft, _ = await self.draft(text="Ответ", conversation_request_id="legacy-draft")
        with db(write=True) as c:
            row = c.execute("SELECT actions FROM proposals WHERE id=?", (draft["id"],)).fetchone()
            envelope = json.loads(row["actions"])
            saved = json.loads(decrypt(envelope["message_draft_ciphertext"]))
            saved.pop("search_snapshot")
            envelope["message_draft_ciphertext"] = encrypt(json.dumps(saved))
            c.execute(
                "UPDATE proposals SET actions=? WHERE id=?", (json.dumps(envelope), draft["id"])
            )
        url = "/api/agent/message-drafts/" + draft["id"]
        self.assertEqual((await self.client.get(url)).status_code, 409)
        self.assertEqual(
            (
                await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
            ).status_code,
            409,
        )

    async def test_search_snapshot_rejects_invalid_foreign_and_deleted_sources(self):
        from app.search_snapshot import current, make

        _, chunk = self.make_document()
        with patch("app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Ответ"))):
            result = await chat(
                self.user, Chat(text="алгебра", request_id="guard-test", search_documents=True)
            )
        source = result["search_sources"][0]
        guard = make([source])
        with db(read_only=True) as c:
            self.assertTrue(current(c, self.user, guard))
            self.assertFalse(current(c, self.other, guard))
            self.assertFalse(current(c, self.user, {"version": 1, "sources": [], "extra": True}))
            self.assertFalse(current(c, self.user, {"version": True, "sources": []}))
            self.assertTrue(current(c, self.user, make([])))
        for sources in ([source, source], [source | {"fingerprint": "broken"}], None):
            with self.assertRaises(HTTPException):
                make(sources)
        with db(write=True) as c:
            c.execute("DELETE FROM chunks WHERE id=? AND user_id=?", (chunk, self.user))
        with db(read_only=True) as c:
            self.assertFalse(current(c, self.user, guard))

    async def test_changed_search_source_is_not_queued(self):
        from app.models import Message
        from app.service import ingest_message

        _, chunk = self.make_document()
        message = ingest_message(
            self.source,
            Message(event_id="search-race", channel_id="77", text="/find алгебра"),
            self.user,
        )
        job = {
            "id": str(uuid4()),
            "kind": "chat",
            "user_id": self.user,
            "payload": json.dumps({"message_id": message["id"]}),
        }

        async def changed_after_response(*args, **kwargs):
            result = await chat(*args, **kwargs)
            with db(write=True) as c:
                c.execute("UPDATE chunks SET text=? WHERE id=?", ("уже изменено", chunk))
            return result

        with (
            patch("app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Ответ"))),
            patch("app.agent.chat", side_effect=changed_after_response),
            self.assertRaises(HTTPException) as error,
        ):
            await dispatch(job)
        self.assertEqual(error.exception.status_code, 409)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM jobs WHERE user_id=? AND dedupe_key=?",
                    (self.user, "reply:" + message["id"]),
                ).fetchone()
            )

    async def test_search_fragment_requires_owner_permission_and_unchanged_content(self):
        document, chunk = self.make_document()
        with patch("app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Ответ"))):
            result = await chat(
                self.user, Chat(text="алгебра", request_id="source-check", search_documents=True)
            )
        source = result["search_sources"][0]
        self.assertEqual(source["chunk_id"], chunk)
        url = "/api/knowledge/fragments/" + chunk
        params = {"fingerprint": source["fingerprint"]}
        response = await self.client.get(url, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["text"], "алгебра примеры")
        self.assertEqual(response.json()["excerpt_first_1200"], "алгебра примеры")
        self.assertEqual(source["context_characters"], len("алгебра примеры"))
        self.assertFalse(response.json()["claim_attribution_verified"])
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertEqual(
            (
                await self.client.get(
                    url, params=params, headers={"Authorization": "Bearer " + self.other}
                )
            ).status_code,
            404,
        )
        with db(write=True) as c:
            c.execute("UPDATE chunks SET text=? WHERE id=?", ("изменённый текст", chunk))
        self.assertEqual((await self.client.get(url, params=params)).status_code, 409)
        with db(write=True) as c:
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,))
        self.assertEqual((await self.client.get(url, params=params)).status_code, 403)

    async def test_search_reports_document_coverage_and_empty_results(self):
        document, _ = self.make_document()
        with db(write=True) as c:
            c.execute(
                "UPDATE documents SET preview=? WHERE id=?",
                (json.dumps({"partial": True}), document),
            )
        model = AsyncMock(return_value=AgentReply(reply="Ответ"))
        with patch("app.agent.ai.generate", model):
            result = await chat(
                self.user, Chat(text="алгебра", request_id="partial-search", search_documents=True)
            )
            self.assertEqual(model.await_args.args[4]["search_excerpts"][0]["coverage"], "partial")
            self.assertEqual(result["search_sources"][0]["coverage"], "partial")
            self.assertEqual(result["search_status"], "matches_found")
            self.assertFalse(result["semantic_support_verified"])
            result = await chat(
                self.user,
                Chat(text="телепортация", request_id="empty-search", search_documents=True),
            )
            self.assertNotIn("search_excerpts", model.await_args.args[4])
            self.assertEqual(result["search_status"], "no_matches_found")
            self.assertEqual(result["search_sources"], [])

    async def test_missing_or_invalid_coverage_is_not_marked_complete(self):
        from app.agent import source_coverage

        for preview in ("{}", "null", "not-json", None):
            with self.subTest(preview=preview):
                self.assertEqual(source_coverage(preview), "unknown")
        self.assertEqual(source_coverage('{"partial":false}'), "complete")

    async def test_search_rejects_coverage_change_during_inference(self):
        document, _ = self.make_document()

        async def changed(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE documents SET preview=? WHERE id=?",
                    (json.dumps({"partial": True}), document),
                )
            return AgentReply(reply="Устаревший ответ")

        with (
            patch("app.agent.ai.generate", side_effect=changed),
            self.assertRaises(HTTPException) as error,
        ):
            await chat(
                self.user,
                Chat(text="алгебра", request_id="changed-coverage", search_documents=True),
            )
        self.assertEqual(error.exception.status_code, 409)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM conversations WHERE request_id=?", ("changed-coverage",)
                ).fetchone()
            )

    async def test_agent_search_reaches_later_chunks_and_reports_bound(self):
        document, _ = self.make_document()
        denied, _ = self.make_document(allowed=False)
        with db(write=True) as c:
            for index in range(2001):
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)",
                    (f"a-{index:04}", self.user, document, index + 1, "другие данные"),
                )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                ("z-allowed", self.user, document, 3000, "уникальныйтермин разрешён"),
            )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                ("z-denied", self.user, denied, 0, "уникальныйтермин секрет"),
            )
        with patch(
            "app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Найдено"))
        ) as model:
            result = await chat(
                self.user,
                Chat(text="уникальныйтермин", request_id="late-search", search_documents=True),
            )
        self.assertEqual([item["chunk_id"] for item in result["search_sources"]], ["z-allowed"])
        self.assertFalse(result["search_scan_truncated"])
        with (
            patch("app.agent.SEARCH_SCAN_LIMIT", 2),
            patch("app.agent.SEARCH_PAGE_SIZE", 1),
            patch(
                "app.agent.ai.generate",
                AsyncMock(return_value=AgentReply(reply="Частичный результат")),
            ) as model,
        ):
            result = await chat(
                self.user,
                Chat(text="уникальныйтермин", request_id="bounded-search", search_documents=True),
            )
        self.assertTrue(result["search_scan_truncated"])
        self.assertEqual(result["search_status"], "scan_incomplete")
        self.assertTrue(model.await_args.args[4]["search_scan_truncated"])

    async def test_literal_evidence_is_bound_to_reply_context_and_current_permissions(self):
        document, chunk = self.make_document()
        text = "алгебра " + "а" * 1200 + "секретнаяконцовка"
        with db(write=True) as c:
            c.execute("UPDATE chunks SET text=? WHERE id=?", (text, chunk))
        with patch(
            "app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Сумма равна четырём"))
        ):
            await chat(
                self.user, Chat(text="алгебра", request_id="evidence-check", search_documents=True)
            )
        url = "/api/agent/search-evidence/verify"
        body = {
            "conversation_request_id": "evidence-check",
            "chunk_id": chunk,
            "claim": "Сумма равна четырём",
            "quote": "алгебра",
        }
        response = await self.client.post(url, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["quote_in_model_context"])
        self.assertFalse(response.json()["semantic_support_verified"])
        self.assertIn("lexical_overlap", response.json())
        self.assertIn("supported_terms", response.json())
        self.assertIn("unsupported_terms", response.json())
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertEqual(
            (await self.client.post(url, json={**body, "quote": "секретнаяконцовка"})).status_code,
            422,
        )
        self.assertEqual(
            (await self.client.post(url, json={**body, "claim": "Этого нет"})).status_code, 422
        )
        self.assertEqual(
            (
                await self.client.post(
                    url, json=body, headers={"Authorization": "Bearer " + self.other}
                )
            ).status_code,
            404,
        )
        with db(write=True) as c:
            c.execute("UPDATE chunks SET text=? WHERE id=?", (text + "!", chunk))
        self.assertEqual((await self.client.post(url, json=body)).status_code, 409)
        with db(write=True) as c:
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,))
        self.assertEqual((await self.client.post(url, json=body)).status_code, 403)

    async def test_search_requires_encryption_before_inference(self):
        with (
            patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": ""}),
            patch("app.agent.ai.generate", AsyncMock()) as model,
        ):
            with self.assertRaises(HTTPException) as error:
                await chat(
                    self.user, Chat(text="алгебра", request_id="no-key", search_documents=True)
                )
            self.assertEqual(error.exception.status_code, 503)
            model.assert_not_awaited()

    async def test_search_cannot_silently_create_an_action(self):
        self.make_document()
        model = AgentReply(
            reply="Suggested", actions=[Action(tool="create_task", task=TaskDraft(title="Task"))]
        )
        with (
            patch("app.agent.ai.generate", AsyncMock(return_value=model)),
            self.assertRaises(HTTPException) as error,
        ):
            await chat(
                self.user, Chat(text="алгебра", request_id="no-action", search_documents=True)
            )
        self.assertEqual(error.exception.status_code, 422)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM conversations WHERE request_id='no-action'").fetchone()
            )

    async def test_search_rejects_changed_material_during_inference(self):
        _, chunk = self.make_document()

        async def changed(*args, **kwargs):
            with db(write=True) as c:
                c.execute("UPDATE chunks SET text='changed' WHERE id=?", (chunk,))
            return AgentReply(reply="Stale answer")

        with (
            patch("app.agent.ai.generate", side_effect=changed),
            self.assertRaises(HTTPException) as error,
        ):
            await chat(self.user, Chat(text="алгебра", request_id="changed", search_documents=True))
        self.assertEqual(error.exception.status_code, 409)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM conversations WHERE request_id='changed'").fetchone()
            )

    async def test_derived_draft_is_blocked_if_document_permission_is_revoked(self):
        document, _ = self.make_document()
        with patch(
            "app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Document answer"))
        ):
            await chat(self.user, Chat(text="алгебра", request_id="answer", search_documents=True))
        draft, _ = await self.draft(text="Document answer", conversation_request_id="answer")
        url = "/api/agent/message-drafts/" + draft["id"]
        self.assertEqual(
            (
                await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
            ).status_code,
            200,
        )
        with db(write=True) as c:
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,))
        self.assertEqual((await self.client.get(url)).status_code, 403)
        history = (await self.client.get("/api/agent/message-drafts")).json()["items"]
        self.assertEqual(
            history,
            [
                {
                    "id": draft["id"],
                    "status": "applied",
                    "delivery_state": "queued",
                    "content_redacted": True,
                }
            ],
        )
        job = claim()
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual(await dispatch(job), {"status": "discarded"})
            send.assert_not_awaited()

    def test_delivery_states_never_claim_read_or_unverified_success(self):
        from app.agent_message_tools import _delivery_state

        draft = {"expires_at": 200}
        with patch("app.agent_message_tools.time.time", return_value=100):
            examples = [
                ("pending", None, "awaiting_confirmation"),
                ("pending", {"status": "pending", "result": None}, "unknown"),
                ("applied", None, "unknown"),
                ("applied", {"status": "pending", "result": None}, "queued"),
                ("applied", {"status": "running", "result": None}, "sending"),
                (
                    "applied",
                    {"status": "completed", "result": {"status": "sent"}},
                    "accepted_by_provider",
                ),
                ("applied", {"status": "completed", "result": {"status": "discarded"}}, "not_sent"),
                ("applied", {"status": "completed", "result": {}}, "unknown"),
                ("applied", {"status": "completed", "result": {"status": []}}, "unknown"),
                ("applied", {"status": "completed", "result": None}, "unknown"),
                ("applied", {"status": "delivery_unknown", "result": None}, "unknown"),
                ("applied", {"status": "failed", "result": None}, "failed"),
                ("cancelled", {"status": "cancelled", "result": None}, "cancelled"),
                ("cancelled", {"status": "completed", "result": {"status": "sent"}}, "unknown"),
            ]
            for status, delivery, expected in examples:
                with self.subTest(status=status, delivery=delivery):
                    self.assertEqual(_delivery_state(status, draft, delivery), expected)
        with patch("app.agent_message_tools.time.time", return_value=200):
            self.assertEqual(_delivery_state("pending", draft, None), "expired")

    async def test_receipt_distinguishes_provider_acceptance_unknown_and_expired(self):
        draft, _ = await self.draft()
        url = "/api/agent/message-drafts/" + draft["id"]
        with patch("app.agent_message_tools.time.time", return_value=draft["expires_at"]):
            self.assertEqual(
                (await self.client.get(url + "/receipt")).json()["delivery_state"], "expired"
            )
            self.assertEqual(
                (
                    await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
                ).status_code,
                409,
            )

        second, _ = await self.draft()
        second_url = "/api/agent/message-drafts/" + second["id"]
        self.assertEqual(
            (
                await self.client.post(second_url + "/confirm", json={"digest": second["digest"]})
            ).status_code,
            200,
        )
        with db(write=True) as c:
            c.execute(
                "UPDATE jobs SET status='completed',result=? WHERE dedupe_key=?",
                (
                    json.dumps({"status": "sent", "provider_id": "private"}),
                    "agent-message:" + second["id"],
                ),
            )
        response = await self.client.get(second_url + "/receipt")
        self.assertEqual(response.json()["delivery_state"], "accepted_by_provider")
        self.assertNotIn("provider_id", response.text)
        self.assertNotIn("private", response.text)
        with db(write=True) as c:
            c.execute(
                "UPDATE jobs SET status='delivery_unknown',result=NULL WHERE dedupe_key=?",
                ("agent-message:" + second["id"],),
            )
        self.assertEqual(
            (await self.client.get(second_url + "/receipt")).json()["delivery_state"], "unknown"
        )

    async def test_redacted_receipt_keeps_delivery_status_without_disclosing_content(self):
        from app.telegram_ui import act

        _, chunk = self.make_document()
        with patch(
            "app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Private answer"))
        ):
            await chat(
                self.user, Chat(text="алгебра", request_id="receipt-source", search_documents=True)
            )
        draft, _ = await self.draft(text="Private answer", conversation_request_id="receipt-source")
        url = "/api/agent/message-drafts/" + draft["id"]
        initial = await self.client.get(url + "/receipt")
        self.assertEqual(initial.json()["delivery_state"], "awaiting_confirmation")
        self.assertEqual(initial.headers["cache-control"], "private, no-store")
        self.assertEqual(
            (
                await self.client.get(
                    url + "/receipt", headers={"Authorization": "Bearer " + self.other}
                )
            ).status_code,
            404,
        )
        self.assertEqual(
            (
                await self.client.post(url + "/confirm", json={"digest": draft["digest"]})
            ).status_code,
            200,
        )
        with db(write=True) as c:
            c.execute("UPDATE chunks SET text=? WHERE id=?", ("изменено", chunk))
        self.assertEqual((await self.client.get(url)).status_code, 409)
        history = (await self.client.get("/api/agent/message-drafts")).json()["items"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["delivery_state"], "queued")
        self.assertTrue(history[0]["content_redacted"])
        self.assertNotIn("Private answer", json.dumps(history))
        self.assertNotIn("-100100", json.dumps(history))
        self.assertNotIn("digest", history[0])
        text, _ = act(self.user, "ms:" + draft["id"], binding=(self.source, "77"))
        self.assertIn("ожидает отправки", text)
        job = claim()
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            result = await dispatch(job)
            self.assertEqual(result, {"status": "discarded"})
            send.assert_not_awaited()
        self.assertTrue(complete(job, result))
        receipt = (await self.client.get(url + "/receipt")).json()
        self.assertEqual(receipt["delivery_state"], "not_sent")
        self.assertEqual(set(receipt), {"id", "status", "delivery_state", "content_redacted"})
        text, _ = act(self.user, "ms:" + draft["id"], binding=(self.source, "77"))
        self.assertIn("не отправлено", text)
        with self.assertRaises(HTTPException) as error:
            act(self.user, "ms:" + draft["id"], binding=(self.source, "-100100"))
        self.assertEqual(error.exception.status_code, 403)

    async def test_semantic_chat_search_with_embedding_and_fallback(self):
        document, chunk = self.make_document()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO local_vectors VALUES(?,?,?,?)",
                (self.user, chunk, "ollama:test-embed", json.dumps([1.0, 0.0])),
            )
        env = {
            "KNOWLY_EMBED_PROVIDER": "ollama",
            "OLLAMA_EMBED_MODEL": "test-embed",
            "OLLAMA_URL": "http://127.0.0.1:11434",
        }
        with patch.dict(os.environ, env):
            with (
                patch("app.knowledge.embed", AsyncMock(return_value=[1.0, 0.0])),
                patch(
                    "app.agent.ai.generate",
                    AsyncMock(return_value=AgentReply(reply="Semantic answer")),
                ),
            ):
                result = await chat(
                    self.user,
                    Chat(text="тригонометрия", request_id="semantic-chat", search_documents=True),
                )
                self.assertEqual(result["search_method"], "semantic")
                self.assertEqual(result["search_status"], "matches_found")
                self.assertEqual(result["search_sources"][0]["chunk_id"], chunk)
                self.assertFalse(result["semantic_support_verified"])

            # Fallback to lexical when embedding provider raises 503
            with (
                patch(
                    "app.knowledge.embed",
                    AsyncMock(side_effect=HTTPException(503, "Ollama down")),
                ),
                patch(
                    "app.agent.ai.generate",
                    AsyncMock(return_value=AgentReply(reply="Lexical fallback")),
                ),
            ):
                result = await chat(
                    self.user,
                    Chat(text="алгебра", request_id="lexical-fallback", search_documents=True),
                )
                self.assertEqual(result["search_method"], "lexical")
                self.assertEqual(result["search_status"], "matches_found")

    async def test_semantic_chat_search_unusable_zero_vector_and_denied_policy(self):
        document, chunk = self.make_document()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO local_vectors VALUES(?,?,?,?)",
                (self.user, chunk, "ollama:test-embed", json.dumps([1.0, 0.0])),
            )
        env = {
            "KNOWLY_EMBED_PROVIDER": "ollama",
            "OLLAMA_EMBED_MODEL": "test-embed",
            "OLLAMA_URL": "http://127.0.0.1:11434",
        }
        with patch.dict(os.environ, env):
            # Unusable zero vector returns no matches
            with (
                patch("app.knowledge.embed", AsyncMock(return_value=[0.0, 0.0])),
                patch(
                    "app.agent.ai.generate",
                    AsyncMock(return_value=AgentReply(reply="Empty answer")),
                ),
            ):
                result = await chat(
                    self.user,
                    Chat(
                        text="неизвестныйтермин",
                        request_id="zero-vector",
                        search_documents=True,
                    ),
                )
                self.assertEqual(result["search_method"], "semantic")
                self.assertEqual(result["search_status"], "no_matches_found")
                self.assertEqual(result["search_sources"], [])

            # Revoked document policy filters out semantic search result
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,)
                )
            with (
                patch("app.knowledge.embed", AsyncMock(return_value=[1.0, 0.0])),
                patch(
                    "app.agent.ai.generate",
                    AsyncMock(return_value=AgentReply(reply="Denied answer")),
                ),
            ):
                result = await chat(
                    self.user,
                    Chat(text="тригонометрия", request_id="denied-semantic", search_documents=True),
                )
                self.assertEqual(result["search_sources"], [])
                self.assertEqual(result["search_status"], "no_matches_found")


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class AgentToolsPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()

    def test_postgres_terminal_cleanup_preserves_deferred_jobs(self):
        from app.service import enqueue
        from app.watch import redact_terminal_drafts

        user = str(uuid4())
        with db(write=True) as c:
            completed = enqueue(c, user, "reply", {"text": "private"}, "agent-message:done")
            deferred = enqueue(c, user, "reply", {"text": "retry"}, "agent-message:deferred")
            c.execute("UPDATE jobs SET status='completed' WHERE id=?", (completed,))
            c.execute(
                "UPDATE jobs SET status='failed',error='OutboundDeferred' WHERE id=?", (deferred,)
            )
            redact_terminal_drafts(c)
            self.assertEqual(
                c.execute("SELECT payload FROM jobs WHERE id=?", (completed,)).fetchone()[
                    "payload"
                ],
                "{}",
            )
            self.assertIn(
                "retry",
                c.execute("SELECT payload FROM jobs WHERE id=?", (deferred,)).fetchone()["payload"],
            )
            c.execute("DELETE FROM jobs WHERE user_id=?", (user,))

    def test_draft_confirmation_history_and_private_rls(self):
        from concurrent.futures import ThreadPoolExecutor

        from app.agent_message_tools import confirm, create, history
        from app.api_core import MessageDraft

        user, other, source = str(uuid4()), str(uuid4()), str(uuid4())

        def remove_synthetic_jobs():
            with db(write=True) as c:
                c.execute("DELETE FROM jobs WHERE user_id=?", (user,))

        self.addCleanup(remove_synthetic_jobs)
        env = {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(), "KNOWLY_AUTH_MODE": "local"}
        with patch.dict(os.environ, env):
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["-100100"]')
                )
                c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, "[]"))
                c.execute(
                    "INSERT INTO source_secrets VALUES(?,?,?)",
                    (source, user, encrypt(json.dumps({"bot_token": "synthetic"}))),
                )
            draft = create(
                user,
                MessageDraft(
                    request_id="postgres-case",
                    source_id=source,
                    channel_id="-100100",
                    text="Private synthetic message",
                ),
            )
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(
                    pool.map(lambda _: confirm(user, draft["id"], draft["digest"]), range(2))
                )
            self.assertEqual([r["delivery"]["status"] for r in results], ["pending", "pending"])
            self.assertEqual(history(user)["items"][0]["id"], draft["id"])
            self.assertEqual(history(other)["items"], [])
            with db() as c:
                c.execute("SET LOCAL ROLE authenticated")
                c.execute("SELECT set_config('request.jwt.claim.sub',?,true)", (user,))
                row = c.execute(
                    "SELECT actions FROM proposals WHERE user_id=? AND id=?", (user, draft["id"])
                ).fetchone()
                self.assertNotIn("Private synthetic message", row["actions"])
                c.execute("SELECT set_config('request.jwt.claim.sub',?,true)", (other,))
                self.assertIsNone(
                    c.execute("SELECT actions FROM proposals WHERE id=?", (draft["id"],)).fetchone()
                )
