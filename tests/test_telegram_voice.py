"""Telegram voice ingestion, explicit cloud authorization, and safe routing."""

import asyncio
import base64
import json
import os
import time
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from app import worker
from app.db import changed, db, revision
from tests import test_connector_regressions as fixture
from tests.test_miniapp import signed

VOICE_OGG = base64.b64decode(
    "T2dnUwACAAAAAAAAAAA1mfmdAAAAAJBQjEIBE09wdXNIZWFkAQE4AYC7AAAAAABPZ2dTAAAAAAAAAAAAADWZ+Z0BAAAAOVelRgE9T3B1c1RhZ3MMAAAATGF2ZjYxLjcuMTAzAQAAAB0AAABlbmNvZGVyPUxhdmM2MS4xOS4xMDEgbGlib3B1c09nZ1MABPgTAAAAAAAANZn5nQIAAACG7CCzBgMDAwMDA/j//vj//vj//vj//vj//vj//g=="
)


class TelegramVoice(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.ConnectorRegressions.asyncSetUp
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source

    async def prepare(self):
        source, creds = await self.source("telegram", ["77"])
        with db(write=True) as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
        return source, creds

    async def send_voice(
        self,
        source,
        update=501,
        chat_type="private",
        sender=77,
        duration=6,
        file_size=512,
        caption=None,
    ):
        return await self.client.post(
            f"/hooks/telegram/{source}",
            headers={"x-telegram-bot-api-secret-token": "s" * 32},
            json={
                "update_id": update,
                "message": {
                    "message_id": update,
                    "date": int(time.time()),
                    "chat": {"id": 77, "type": chat_type},
                    "from": {"id": sender},
                    **({"caption": caption} if caption is not None else {}),
                    "voice": {
                        "file_id": "test_SecretVoiceFile_1",
                        "duration": duration,
                        "file_size": file_size,
                    },
                },
            },
        )

    async def grant(self, source, creds, enabled=True):
        return await self.client.post(
            f"/mini/{source}/settings/voice-consent",
            json={
                "init_data": signed(creds["bot_token"]),
                "enabled": enabled,
                "confirms_data_processing": enabled,
            },
        )

    def claim(self, kind):
        job = worker.claim("work")
        self.assertIsNotNone(job)
        self.assertEqual(job["kind"], kind)
        return job

    async def transcribed_chat(self, source, text, update):
        self.assertEqual((await self.send_voice(source, update)).status_code, 200)
        job = self.claim("voice_transcribe")
        with (
            patch("app.connectors.download_attachment", AsyncMock(return_value=VOICE_OGG)),
            patch("app.local_media.transcribe", AsyncMock(return_value={"text": text})),
        ):
            result = await worker.dispatch(job)
        self.assertEqual(result["status"], "transcribed")
        self.assertTrue(worker.complete(job, result))
        return self.claim("chat")

    async def test_spoken_web_search_requires_consent_and_sends_only_recognized_query(self):
        source, _ = await self.prepare()
        requests = []

        @asynccontextmanager
        async def fake_client():
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request: (
                        requests.append(request)
                        or httpx.Response(200, json={"web": {"results": []}})
                    )
                )
            ) as client:
                yield client

        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "synthetic"}),
            patch("app.web_search.http_client", fake_client),
            patch("app.agent.chat", AsyncMock()) as chat,
        ):
            job = await self.transcribed_chat(source, "Найди в интернете закон Кулона", 901)
            result = await worker.dispatch(job)
            self.assertTrue(worker.complete(job, result))
            self.assertEqual(requests, [])
            reply = worker.claim("fast")
            self.assertIn("Разрешите", json.loads(reply["payload"])["text"])
            self.assertTrue(worker.complete(reply, {"status": "sent"}))

            grant = await self.client.put(
                "/api/runtime/web-search-consent",
                json={"enabled": True, "confirms_data_processing": True},
            )
            self.assertEqual(grant.status_code, 200, grant.text)
            job = await self.transcribed_chat(source, "Найди в интернете закон Кулона", 902)
            result = await worker.dispatch(job)
            self.assertTrue(worker.complete(job, result))
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].url.params["q"], "закон Кулона")
            reply = worker.claim("fast")
            text = json.loads(reply["payload"])["text"]
            self.assertIn("Распознанный запрос: закон Кулона", text)
            chat.assert_not_awaited()

    async def test_spoken_material_search_uses_existing_read_only_path(self):
        from uuid import uuid4

        from app.models import AgentReply

        source, _ = await self.prepare()
        permitted, forbidden = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            for document, allow in ((permitted, 1), (forbidden, 0)):
                c.execute(
                    "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                    (document, self.user, "Материал.txt", "txt", "{}", "алгебра примеры"),
                )
                c.execute(
                    "INSERT INTO document_policy VALUES(?,?,?,NULL,NULL)",
                    (self.user, document, allow),
                )
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)",
                    (str(uuid4()), self.user, document, 0, "алгебра примеры"),
                )
        job = await self.transcribed_chat(source, "Поищи в моих материалах алгебра", 903)
        model = AsyncMock(return_value=AgentReply(reply="Пример с источником"))
        with patch("app.agent.ai.generate", model):
            result = await worker.dispatch(job)
        self.assertEqual(result["status"], "reply_queued")
        excerpts = model.await_args.args[4]["search_excerpts"]
        self.assertEqual([item["document_id"] for item in excerpts], [permitted])
        reply = worker.claim("fast")
        payload = json.loads(reply["payload"])
        self.assertTrue(payload["document_search"])
        self.assertEqual(payload["search_snapshot"]["sources"][0]["document_id"], permitted)
        self.assertIn("Распознанный запрос: алгебра", payload["text"])

    async def test_voice_slash_search_is_not_executed(self):
        source, _ = await self.prepare()
        job = await self.transcribed_chat(source, "/web закон Кулона", 904)
        response = {
            "reply": "Уточните запрос",
            "actions": [],
            "proposal_id": None,
            "context_origins": [],
        }
        with (
            patch("app.web_search.perform", AsyncMock()) as search,
            patch("app.agent.chat", AsyncMock(return_value=response)) as chat,
        ):
            result = await worker.dispatch(job)
        self.assertEqual(result["status"], "reply_queued")
        search.assert_not_awaited()
        self.assertFalse(chat.await_args.args[1].search_documents)

    def test_spoken_material_intent_is_narrow_and_single_line(self):
        from app.telegram_voice import document_search_query

        self.assertEqual(document_search_query("Найди в моих документах физику"), "физику")
        self.assertEqual(document_search_query("поищи по моим материалам: закон"), "закон")
        for text in (
            "/find физика",
            "найди документы",
            "найди в моих материалах",
            "найди в моих материалах\nфизику",
            "объясни физику",
        ):
            self.assertIsNone(document_search_query(text))

    async def test_local_voice_becomes_safe_chat_not_command(self):
        source, _ = await self.prepare()
        incoming = await self.send_voice(source)
        self.assertEqual(incoming.json()["results"][0]["status"], "accepted")
        duplicate = await self.send_voice(source)
        self.assertEqual(duplicate.json()["results"][0]["status"], "duplicate")
        job = self.claim("voice_transcribe")
        payload = json.loads(job["payload"])
        self.assertEqual(payload["provider"], "local")
        self.assertNotIn("test_SecretVoiceFile_1", job["payload"])
        with (
            patch("app.connectors.download_attachment", AsyncMock(return_value=VOICE_OGG)),
            patch("app.local_media.transcribe", AsyncMock(return_value={"text": "/apply 123"})),
        ):
            result = await worker.dispatch(job)
        self.assertEqual(result["status"], "transcribed")
        self.assertTrue(worker.complete(job, result))
        with db(read_only=True) as c:
            row = c.execute("SELECT payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual(row["payload"], "{}")
            self.assertEqual(
                c.execute(
                    "SELECT text FROM messages WHERE id=?", (payload["message_id"],)
                ).fetchone()["text"],
                "/apply 123",
            )
        chat_job = self.claim("chat")
        with (
            patch("app.agent.apply_proposal", side_effect=AssertionError("command executed")),
            patch(
                "app.agent.chat",
                AsyncMock(
                    return_value={
                        "reply": "Уточните запрос",
                        "actions": [],
                        "proposal_id": None,
                        "context_origins": [],
                    }
                ),
            ) as chat,
        ):
            reply = await worker.dispatch(chat_job)
        self.assertEqual(reply["status"], "reply_queued")
        self.assertEqual(chat.await_args.args[1].text, "/apply 123")

    async def test_groq_consent_is_separate_and_revocation_prevents_upload(self):
        source, creds = await self.prepare()
        await self.client.post(
            f"/mini/{source}/settings/consent",
            json={
                "init_data": signed(creds["bot_token"]),
                "enabled": True,
                "confirms_data_processing": True,
            },
        )
        first = await self.send_voice(source, 501)
        local = self.claim("voice_transcribe")
        self.assertEqual(json.loads(local["payload"])["provider"], "local")
        self.assertTrue(worker.complete(local, {"status": "discarded"}))
        grant = await self.grant(source, creds)
        self.assertEqual(grant.status_code, 200, grant.text)
        incoming = await self.send_voice(source, 502)
        self.assertEqual(incoming.json()["results"][0]["status"], "accepted")
        job = self.claim("voice_transcribe")
        self.assertEqual(json.loads(job["payload"])["provider"], "groq")
        self.assertEqual((await self.grant(source, creds, enabled=False)).status_code, 200)
        with (
            patch("app.connectors.download_attachment", AsyncMock()) as download,
            patch("app.telegram_voice.groq_transcribe", AsyncMock()) as groq,
        ):
            result = await worker.dispatch(job)
        self.assertEqual(result["status"], "discarded")
        download.assert_not_awaited()
        groq.assert_not_awaited()
        self.assertEqual(first.status_code, 200)

    async def test_groq_request_and_revocation_during_download(self):
        source, creds = await self.prepare()
        self.assertEqual((await self.grant(source, creds)).status_code, 200)
        await self.send_voice(source, 601)
        job = self.claim("voice_transcribe")
        received = []

        def handler(request):
            received.append(request)
            return httpx.Response(200, json={"text": "Объясни физику"})

        @asynccontextmanager
        async def fake_client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                yield client

        with (
            patch.dict(os.environ, {"GROQ_API_KEY": "fake-voice-key"}),
            patch("app.connectors.download_attachment", AsyncMock(return_value=VOICE_OGG)),
            patch("app.http_client.http_client", fake_client),
        ):
            result = await worker.dispatch(job)
        self.assertEqual(result["status"], "transcribed")
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0].url.host, "api.groq.com")
        self.assertIn(b"whisper-large-v3-turbo", received[0].content)
        self.assertTrue(worker.complete(job, result))
        chat_job = self.claim("chat")
        self.assertTrue(worker.complete(chat_job, {"status": "discarded"}))
        await self.send_voice(source, 602)
        next_job = self.claim("voice_transcribe")

        async def revoke_during_download(*args, **kwargs):
            with db(write=True) as c:
                revision(c, self.user)
                c.execute(
                    "DELETE FROM cloud_grants WHERE user_id=? AND provider='groq' AND purpose='voice_stt'",
                    (self.user,),
                )
                changed(c, self.user, "privacy.cloud-revoked")
            return VOICE_OGG

        with (
            patch.dict(os.environ, {"GROQ_API_KEY": "fake-voice-key"}),
            patch("app.connectors.download_attachment", side_effect=revoke_during_download),
            patch("app.http_client.http_client", fake_client),
        ):
            result = await worker.dispatch(next_job)
        self.assertEqual(result["status"], "discarded")
        self.assertEqual(len(received), 1)

    async def test_voice_caption_is_encrypted_and_included_in_chat(self):
        source, _ = await self.prepare()
        await self.send_voice(source, 803, caption="Пожалуйста объясни")
        job = self.claim("voice_transcribe")
        self.assertNotIn("Пожалуйста", job["payload"])
        with (
            patch("app.connectors.download_attachment", AsyncMock(return_value=VOICE_OGG)),
            patch("app.local_media.transcribe", AsyncMock(return_value={"text": "закон Кулона"})),
        ):
            result = await worker.dispatch(job)
        self.assertEqual(result["status"], "transcribed")
        with db(read_only=True) as c:
            text = c.execute(
                "SELECT text FROM messages WHERE id=?", (json.loads(job["payload"])["message_id"],)
            ).fetchone()["text"]
        self.assertEqual(text, "Пожалуйста объясни\n\nзакон Кулона")

    async def test_forged_duration_cannot_reach_cloud_provider(self):
        from tests.test_ogg_opus import make_ogg

        source, creds = await self.prepare()
        await self.grant(source, creds)
        await self.send_voice(source, 804, duration=1)
        job = self.claim("voice_transcribe")
        with (
            patch.dict(os.environ, {"GROQ_API_KEY": "fake-voice-key"}),
            patch("app.connectors.download_attachment", AsyncMock(return_value=make_ogg(3003))),
            patch("app.http_client.http_client") as client,
        ):
            with self.assertRaises(HTTPException) as raised:
                await worker.dispatch(job)
        self.assertEqual(raised.exception.status_code, 413)
        self.assertEqual(raised.exception.detail["code"], "VOICE_TOO_LONG")
        client.assert_not_called()

    async def test_local_unavailable_stops_and_removes_sensitive_job_payload(self):
        source, _ = await self.prepare()
        await self.send_voice(source, 801)
        job = self.claim("voice_transcribe")
        failure = HTTPException(503, {"code": "LOCAL_SPEECH_NOT_CONFIGURED"})
        with (
            patch("app.connectors.download_attachment", AsyncMock(return_value=VOICE_OGG)),
            patch("app.local_media.transcribe", AsyncMock(side_effect=failure)),
        ):
            with self.assertRaises(HTTPException) as raised:
                await worker.dispatch(job)
        self.assertTrue(worker.fail(job, raised.exception))
        with db(read_only=True) as c:
            row = c.execute("SELECT status,payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual((row["status"], row["payload"]), ("failed", "{}"))
            notice = c.execute(
                "SELECT payload FROM jobs WHERE user_id=? AND dedupe_key=?",
                (self.user, "job-notice:" + job["id"] + ":failed"),
            ).fetchone()
            self.assertIn("Локальное распознавание", json.loads(notice["payload"])["text"])

    async def test_cancelled_groq_request_is_not_sent_again(self):
        source, creds = await self.prepare()
        await self.grant(source, creds)
        await self.send_voice(source, 802)
        job = self.claim("voice_transcribe")
        requests = []

        def handler(request):
            requests.append(request)
            raise asyncio.CancelledError()

        @asynccontextmanager
        async def fake_client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                yield client

        with (
            patch.dict(os.environ, {"GROQ_API_KEY": "fake-voice-key"}),
            patch("app.connectors.download_attachment", AsyncMock(return_value=VOICE_OGG)),
            patch("app.http_client.http_client", fake_client),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await worker.dispatch(job)
            worker.interrupted(job)
            with db(write=True) as c:
                c.execute("UPDATE jobs SET available_at=0 WHERE id=?", (job["id"],))
                self.assertTrue(
                    json.loads(
                        c.execute("SELECT payload FROM jobs WHERE id=?", (job["id"],)).fetchone()[
                            "payload"
                        ]
                    )["groq_started"]
                )
            retry = self.claim("voice_transcribe")
            with self.assertRaises(HTTPException) as raised:
                await worker.dispatch(retry)
            self.assertEqual(raised.exception.detail["code"], "VOICE_DELIVERY_UNKNOWN")
            self.assertTrue(worker.fail(retry, raised.exception))
        self.assertEqual(len(requests), 1)
        with db(read_only=True) as c:
            row = c.execute("SELECT status,payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual((row["status"], row["payload"]), ("failed", "{}"))

    async def test_nonprivate_and_oversize_do_not_create_voice_jobs(self):
        source, _ = await self.prepare()
        for response in (
            await self.send_voice(source, 701, chat_type="group"),
            await self.send_voice(source, 702, sender=88),
        ):
            self.assertEqual(response.json()["results"][0]["status"], "discarded")
        large = await self.send_voice(source, 703, duration=181)
        self.assertEqual(large.json()["results"][0]["status"], "too_large")
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE kind='voice_transcribe'"
                ).fetchone()["n"],
                0,
            )

    async def test_minor_or_unknown_profile_cannot_enable_cloud_voice(self):
        source, creds = await self.prepare()
        with db(write=True) as c:
            c.execute(
                "UPDATE runtime_preferences SET age_group='minor' WHERE user_id=?", (self.user,)
            )
        denied = await self.grant(source, creds)
        self.assertEqual(denied.status_code, 403)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM cloud_grants WHERE user_id=? AND purpose='voice_stt'",
                    (self.user,),
                ).fetchone()
            )
        with db(write=True) as c:
            c.execute(
                "UPDATE runtime_preferences SET age_group='adult',country='unknown' WHERE user_id=?",
                (self.user,),
            )
        denied = await self.grant(source, creds)
        self.assertEqual(denied.status_code, 403)

    async def test_runtime_voice_grant_requires_explicit_boolean(self):
        await self.prepare()
        body = {
            "provider": "groq",
            "purposes": ["voice_stt"],
            "expires_in_seconds": 3600,
            "acknowledged_external_processing": 1,
        }
        denied = await self.client.post("/api/runtime/cloud-consent", json=body)
        self.assertEqual(denied.status_code, 422)
        body["acknowledged_external_processing"] = True
        accepted = await self.client.post("/api/runtime/cloud-consent", json=body)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["purposes"], ["voice_stt"])

    async def test_voice_consent_requires_explicit_true(self):
        source, creds = await self.prepare()
        url = f"/mini/{source}/settings/voice-consent"
        result = await self.client.post(
            url,
            json={
                "init_data": signed(creds["bot_token"]),
                "enabled": True,
                "confirms_data_processing": False,
            },
        )
        self.assertEqual(result.status_code, 422)
        self.assertEqual((await self.grant(source, creds)).status_code, 200)
        settings = await self.client.post(
            f"/mini/{source}/settings", json={"init_data": signed(creds["bot_token"])}
        )
        self.assertIn("voice_stt", settings.json()["grants"])
