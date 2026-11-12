"""Explicit, provenance-aware Telegram voice replies follow delivered text."""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from app import worker
from app.db import changed, db, revision
from app.outbound import OutboundDeferred
from app.telegram_voice_reply import requested, speech, wants
from tests import test_connector_regressions as fixture
from tests import test_telegram_voice as voice_fixture
from tests.test_miniapp import signed


class VoiceReply(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.ConnectorRegressions.asyncSetUp
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source
    telegram = fixture.ConnectorRegressions.telegram

    async def settings(self, source, creds, mode="always", version=0):
        return await self.client.post(
            f"/mini/{source}/settings/voice-reply",
            json={
                "init_data": signed(creds["bot_token"]),
                "mode": mode,
                "language": "ru",
                "variant": "default",
                "speed": 175,
                "expected_version": version,
            },
        )

    def claim(self, kind, lane="work"):
        job = worker.claim(lane)
        self.assertIsNotNone(job)
        self.assertEqual(job["kind"], kind)
        return job

    async def prepare_reply(self, source, text="Объясни физику", incoming_voice=False):
        response = await self.telegram(source, text, 777)
        self.assertEqual(response.json()["results"][0]["status"], "accepted")
        chat_job = self.claim("chat")
        if incoming_voice:
            payload = json.loads(chat_job["payload"])
            payload["voice_input"] = True
            chat_job["payload"] = json.dumps(payload)
        message_id = json.loads(chat_job["payload"])["message_id"]
        fake_response = {
            "reply": "Ответ по физике",
            "actions": [],
            "proposal_id": None,
            "context_origins": [{"kind": "message", "id": message_id, "scope": "source"}],
        }
        with patch("app.agent.chat", AsyncMock(return_value=fake_response)):
            result = await worker.dispatch(chat_job)
        self.assertEqual(result["status"], "reply_queued")
        self.assertTrue(worker.complete(chat_job, result))
        reply_job = self.claim("reply", "fast")
        return reply_job, message_id

    async def deliver_text(self, reply_job):
        with patch("app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})):
            return await worker.dispatch(reply_job)

    def add_search_snapshot(self, job, snapshot=None):
        payload = json.loads(job["payload"])
        payload.update(
            document_search=True,
            search_snapshot=snapshot or {"version": 1, "sources": []},
        )
        job["payload"] = json.dumps(payload)
        with db(write=True) as c:
            c.execute("UPDATE jobs SET payload=? WHERE id=?", (job["payload"], job["id"]))

    async def test_changed_search_source_during_synthesis_discards_voice(self):
        from uuid import uuid4

        from app.agent import source_coverage
        from app.knowledge import fragment_fingerprint
        from app.search_snapshot import make

        source, creds = await self.source("telegram", ["77"])
        await self.settings(source, creds)
        parent, _ = await self.prepare_reply(source)
        document, chunk = str(uuid4()), str(uuid4())
        text = "Вымышленный учебный материал"
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, self.user, "Материал.txt", "txt", "{}", text),
            )
            c.execute(
                "INSERT INTO document_policy VALUES(?,?,?,NULL,NULL)", (self.user, document, 1)
            )
            c.execute("INSERT INTO chunks VALUES(?,?,?,?,?)", (chunk, self.user, document, 0, text))
        snapshot = make(
            [
                {
                    "chunk_id": chunk,
                    "document_id": document,
                    "name": "Материал.txt",
                    "fragment": 1,
                    "context_characters": len(text),
                    "coverage": source_coverage("{}"),
                    "fingerprint": fragment_fingerprint(document, 0, text),
                }
            ]
        )
        self.add_search_snapshot(parent, snapshot)
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        job = self.claim("voice_reply")
        saved = json.loads(job["payload"])
        self.assertTrue(saved["document_search"])
        self.assertEqual(saved["search_snapshot"], snapshot)
        self.assertNotIn(text, job["payload"])

        async def change_source(*args):
            with db(write=True) as c:
                c.execute("UPDATE chunks SET text=? WHERE id=?", ("Новый текст", chunk))
            return voice_fixture.VOICE_OGG

        with (
            patch("app.local_media.speak_ogg", side_effect=change_source),
            patch("app.connectors.send_telegram_voice", AsyncMock()) as send,
        ):
            self.assertEqual(await worker.dispatch(job), {"status": "discarded"})
            send.assert_not_awaited()

    async def test_changed_search_source_after_text_prevents_voice_queue(self):
        source, creds = await self.source("telegram", ["77"])
        await self.settings(source, creds)
        parent, _ = await self.prepare_reply(source)
        self.add_search_snapshot(parent)
        valid = True

        async def send_text(*args, **kwargs):
            nonlocal valid
            valid = False
            return {"status": "sent"}

        with (
            patch("app.search_snapshot.current", side_effect=lambda *args: valid),
            patch("app.connectors.send_reply", side_effect=send_text),
        ):
            self.assertTrue(worker.complete(parent, await worker.dispatch(parent)))
        with db(read_only=True) as c:
            count = c.execute("SELECT count(*) AS n FROM jobs WHERE kind='voice_reply'").fetchone()
        self.assertEqual(count["n"], 0)

    async def test_legacy_voice_job_without_guard_version_is_discarded(self):
        source, creds = await self.source("telegram", ["77"])
        await self.settings(source, creds)
        parent, _ = await self.prepare_reply(source)
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        job = self.claim("voice_reply")
        payload = json.loads(job["payload"])
        del payload["guard_version"]
        job["payload"] = json.dumps(payload)
        with patch("app.local_media.speak_ogg", AsyncMock()) as speak:
            self.assertEqual(await worker.dispatch(job), {"status": "discarded"})
            speak.assert_not_awaited()

    def test_document_search_guard_rejects_missing_or_malformed_snapshot(self):
        from app.telegram_voice_reply import _search_current

        with db(read_only=True) as c:
            self.assertFalse(_search_current(c, self.user, {"document_search": True}))
            self.assertFalse(
                _search_current(c, self.user, {"document_search": True, "search_snapshot": None})
            )
            self.assertFalse(_search_current(c, self.user, {"document_search": False}))

    async def test_settings_are_private_per_bot_and_conflict_safe(self):
        source, creds = await self.source("telegram", ["77"])
        other_source, _ = await self.source("telegram", ["77"])
        url = f"/api/runtime/voice-reply/{source}"
        default = await self.client.get(url)
        self.assertEqual(default.json()["mode"], "text")
        self.assertEqual(default.headers["cache-control"], "private, no-store")
        saved = await self.settings(source, creds)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["version"], 1)
        self.assertEqual((await self.settings(source, creds)).status_code, 409)
        self.assertEqual(
            (await self.client.get(f"/api/runtime/voice-reply/{other_source}")).json()["mode"],
            "text",
        )
        with db(write=True) as c:
            from uuid import uuid4

            other = str(uuid4())
            import hashlib

            c.execute(
                "INSERT INTO users VALUES(?,?)", (other, hashlib.sha256(other.encode()).hexdigest())
            )
        denied = await self.client.get(url, headers={"Authorization": "Bearer " + other})
        self.assertEqual(denied.status_code, 404)

    async def test_default_does_not_queue_audio(self):
        source, _ = await self.source("telegram", ["77"])
        parent, _ = await self.prepare_reply(source)
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM jobs WHERE kind='voice_reply'").fetchone()[
                    "n"
                ],
                0,
            )

    async def test_voice_mode_responds_only_to_voice_input(self):
        source, creds = await self.source("telegram", ["77"])
        self.assertEqual((await self.settings(source, creds, mode="voice")).status_code, 200)
        parent, _ = await self.prepare_reply(source, incoming_voice=True)
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        self.assertEqual(self.claim("voice_reply")["kind"], "voice_reply")

    async def test_request_mode_accepts_natural_voice_request(self):
        source, creds = await self.source("telegram", ["77"])
        self.assertEqual((await self.settings(source, creds, mode="request")).status_code, 200)
        parent, _ = await self.prepare_reply(source, text="Объясни закон Кулона голосом")
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        self.assertEqual(self.claim("voice_reply")["kind"], "voice_reply")

    async def test_text_delivery_precedes_audio_and_payload_is_encrypted(self):
        source, creds = await self.source("telegram", ["77"])
        self.assertEqual((await self.settings(source, creds)).status_code, 200)
        parent, _ = await self.prepare_reply(source)
        result = await self.deliver_text(parent)
        self.assertEqual(result["status"], "sent")
        job = self.claim("voice_reply")
        self.assertNotIn("Ответ по физике", job["payload"])
        with self.assertRaises(OutboundDeferred):
            await worker.dispatch(job)
        self.assertTrue(worker.complete(parent, result))
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 3}})

        @asynccontextmanager
        async def fake_client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                yield client

        with (
            patch("app.local_media.speak_ogg", AsyncMock(return_value=voice_fixture.VOICE_OGG)),
            patch("app.connectors.http_client", fake_client),
        ):
            sent = await worker.dispatch(job)
        self.assertEqual(sent["status"], "sent")
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0].url.path.endswith("/sendVoice"))
        self.assertIn(voice_fixture.VOICE_OGG, requests[0].content)
        self.assertTrue(worker.complete(job, sent))
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT payload FROM jobs WHERE id=?", (job["id"],)).fetchone()[
                    "payload"
                ],
                "{}",
            )

    async def test_disabling_voice_during_synthesis_discards_audio(self):
        source, creds = await self.source("telegram", ["77"])
        self.assertEqual((await self.settings(source, creds)).status_code, 200)
        parent, _ = await self.prepare_reply(source)
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        job = self.claim("voice_reply")

        async def disable(*args):
            result = await self.settings(source, creds, mode="text", version=1)
            self.assertEqual(result.status_code, 200, result.text)
            return voice_fixture.VOICE_OGG

        with (
            patch("app.local_media.speak_ogg", side_effect=disable),
            patch("app.connectors.send_telegram_voice", AsyncMock()) as send,
        ):
            self.assertEqual(await worker.dispatch(job), {"status": "discarded"})
            send.assert_not_awaited()

    async def test_revocation_immediately_before_send_prevents_network_request(self):
        from app.outbound import OutputDiscarded
        from app.telegram_voice_reply import mark_started
        from app.telegram_voice_settings import VoiceReplySettings, save_locked

        source, creds = await self.source("telegram", ["77"])
        self.assertEqual((await self.settings(source, creds)).status_code, 200)
        parent, _ = await self.prepare_reply(source)
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        job = self.claim("voice_reply")
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"ok": True})

        @asynccontextmanager
        async def fake_client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                yield client

        def disable_before_send(*args):
            with db(write=True) as c:
                revision(c, self.user)
                save_locked(
                    c, self.user, source, VoiceReplySettings(mode="text", expected_version=1)
                )
            return mark_started(*args)

        with (
            patch("app.local_media.speak_ogg", AsyncMock(return_value=voice_fixture.VOICE_OGG)),
            patch("app.connectors.http_client", fake_client),
            patch("app.telegram_voice_reply.mark_started", side_effect=disable_before_send),
        ):
            with self.assertRaises(OutputDiscarded):
                await worker.dispatch(job)
        self.assertEqual(requests, [])

    async def test_revoking_origin_during_synthesis_discards_audio(self):
        from app.provenance import retire_origin

        source, creds = await self.source("telegram", ["77"])
        await self.settings(source, creds)
        parent, message_id = await self.prepare_reply(source)
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        job = self.claim("voice_reply")

        async def revoke(*args):
            with db(write=True) as c:
                revision(c, self.user)
                retire_origin(c, self.user, "message", message_id)
                changed(c, self.user, "message.revoked", message_id)
            return voice_fixture.VOICE_OGG

        with (
            patch("app.local_media.speak_ogg", side_effect=revoke),
            patch("app.connectors.send_telegram_voice", AsyncMock()) as send,
        ):
            self.assertEqual(await worker.dispatch(job), {"status": "discarded"})
            send.assert_not_awaited()

    async def test_unknown_delivery_is_never_sent_twice(self):
        source, creds = await self.source("telegram", ["77"])
        await self.settings(source, creds)
        parent, _ = await self.prepare_reply(source)
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        job = self.claim("voice_reply")
        requests = []

        def handler(request):
            requests.append(request)
            raise asyncio.CancelledError()

        @asynccontextmanager
        async def fake_client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                yield client

        with (
            patch("app.local_media.speak_ogg", AsyncMock(return_value=voice_fixture.VOICE_OGG)),
            patch("app.connectors.http_client", fake_client),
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
                    )["delivery_started"]
                )
            retry = self.claim("voice_reply")
            with self.assertRaises(HTTPException) as error:
                await worker.dispatch(retry)
            self.assertEqual(error.exception.detail["code"], "VOICE_DELIVERY_UNKNOWN")
            self.assertTrue(worker.fail(retry, error.exception))
        self.assertEqual(len(requests), 1)
        with db(read_only=True) as c:
            row = c.execute("SELECT status,payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual((row["status"], row["payload"]), ("delivery_unknown", "{}"))

    async def test_terminal_deferral_clears_voice_payload_only_after_final_attempt(self):
        source, creds = await self.source("telegram", ["77"])
        await self.settings(source, creds)
        parent, _ = await self.prepare_reply(source)
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        job = self.claim("voice_reply")
        self.assertTrue(worker.fail(job, OutboundDeferred(1)))
        with db(write=True) as c:
            row = c.execute("SELECT status,payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual(row["status"], "pending")
            self.assertIn("text_cipher", row["payload"])
            c.execute("UPDATE jobs SET available_at=0,attempts=4 WHERE id=?", (job["id"],))
        job = self.claim("voice_reply")
        self.assertTrue(worker.fail(job, OutboundDeferred(1, charge_attempt=True)))
        with db(read_only=True) as c:
            row = c.execute("SELECT status,payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual((row["status"], row["payload"]), ("failed", "{}"))

    async def test_failed_text_delivery_never_schedules_voice(self):
        source, creds = await self.source("telegram", ["77"])
        await self.settings(source, creds)
        parent, _ = await self.prepare_reply(source)
        with patch(
            "app.connectors.send_reply", AsyncMock(side_effect=HTTPException(502, "network"))
        ):
            with self.assertRaises(HTTPException) as error:
                await worker.dispatch(parent)
        self.assertTrue(worker.fail(parent, error.exception))
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT status FROM jobs WHERE id=?", (parent["id"],)).fetchone()[
                    "status"
                ],
                "delivery_unknown",
            )
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM jobs WHERE kind='voice_reply'").fetchone()[
                    "n"
                ],
                0,
            )

    async def test_unconfigured_local_tts_reports_failure_without_resending_text(self):
        source, creds = await self.source("telegram", ["77"])
        await self.settings(source, creds)
        parent, _ = await self.prepare_reply(source)
        self.assertTrue(worker.complete(parent, await self.deliver_text(parent)))
        job = self.claim("voice_reply")
        with patch(
            "app.local_media.speak_ogg",
            AsyncMock(side_effect=HTTPException(503, {"code": "LOCAL_TTS_NOT_CONFIGURED"})),
        ):
            with self.assertRaises(HTTPException) as error:
                await worker.dispatch(job)
        self.assertTrue(worker.fail(job, error.exception))
        with db(read_only=True) as c:
            row = c.execute("SELECT status,payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertEqual((row["status"], row["payload"]), ("failed", "{}"))
            notice = c.execute(
                "SELECT payload FROM jobs WHERE user_id=? AND dedupe_key=?",
                (self.user, "voice-reply-error:" + job["id"]),
            ).fetchone()
            self.assertIn("Голосовой ответ не удалось", json.loads(notice["payload"])["text"])

    async def test_text_failure_or_audio_capacity_never_resends_text(self):
        source, creds = await self.source("telegram", ["77"])
        await self.settings(source, creds)
        parent, _ = await self.prepare_reply(source)
        with (
            patch("app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})),
            patch("app.telegram_voice_reply.schedule", side_effect=HTTPException(429, "full")),
        ):
            result = await worker.dispatch(parent)
        self.assertEqual(result, {"status": "sent"})
        self.assertTrue(worker.complete(parent, result))
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM jobs WHERE kind='voice_reply'").fetchone()[
                    "n"
                ],
                0,
            )

    def test_modes_and_shortened_audio(self):
        self.assertFalse(wants("text", True, True))
        self.assertTrue(wants("voice", True, False))
        self.assertFalse(wants("voice", False, True))
        self.assertTrue(wants("request", False, requested("Объясни это голосом")))
        self.assertFalse(wants("request", False, requested("Привет")))
        self.assertTrue(wants("always", False, False))
        value, partial = speech("x" * 900 + " https://example.org")
        self.assertTrue(partial)
        self.assertLessEqual(len(value), 700)
        self.assertNotIn("https://", value)


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class SyntheticTTS(unittest.IsolatedAsyncioTestCase):
    async def test_real_ffmpeg_encodes_synthetic_espeak_wav_as_ogg_opus(self):
        from app.local_media import speak_ogg
        from app.ogg_opus import validate

        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "espeak-ng"
            binary.write_text(
                "#!/usr/bin/python3\nimport sys,wave\nw=wave.open(sys.stdout.buffer,'wb')\nw.setnchannels(1)\nw.setsampwidth(2)\nw.setframerate(16000)\nw.writeframes(bytes(3200))\nw.close()\n"
            )
            binary.chmod(0o700)
            original = shutil.which

            def which(name):
                return str(binary) if name == "espeak-ng" else original(name)

            with (
                patch("app.local_media.shutil.which", side_effect=which),
                patch.dict(os.environ, {"KNOWLY_PARSER_SANDBOX": "limits"}),
            ):
                data = await speak_ogg("Проверка", "ru", "default", 175)
            self.assertTrue(data.startswith(b"OggS"))
            self.assertGreater(validate(data), 0)
