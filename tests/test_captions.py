"""Caption parsing preserves timestamps and requires explicit rights on upload."""

import base64
import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.captions import MAX_INPUT, parse
from app.documents import inspect_file, parse_bytes, validate_parsed
from tests import test_connector_regressions as fixture
from tests.test_miniapp import signed

VTT = b"WEBVTT\n\n00:00:01.000 --> 00:00:03.500\n<v Alice>Hello <b>world</b></v>\n\n00:00:04.000 --> 00:00:06.000\nSecond cue\n"
SRT = "1\n00:00:01,000 --> 00:00:02,500\nЗакон Кулона\n\n2\n00:00:02,400 --> 00:00:04,000\nВзаимодействие зарядов\n".encode()


class CaptionParser(unittest.TestCase):
    def test_vtt_preserves_speaker_and_intervals(self):
        result = validate_parsed(parse_bytes("vtt", VTT))
        self.assertEqual(result["kind"], "document")
        self.assertFalse(result["partial"])
        self.assertIn("[00:00:01.000 – 00:00:03.500] Alice: Hello world", result["text"])
        self.assertIn("[00:00:04.000 – 00:00:06.000] Second cue", result["text"])

    def test_srt_overlap_and_utf8_are_preserved(self):
        value = validate_parsed(parse_bytes("srt", SRT))
        self.assertIn("[00:00:01.000 – 00:00:02.500] Закон Кулона", value["text"])
        self.assertIn("[00:00:02.400 – 00:00:04.000] Взаимодействие зарядов", value["text"])

    def test_webvtt_inline_timing_and_non_content_blocks(self):
        data = b"WEBVTT\n\nNOTE metadata\nnot a cue\n\n00:01.000 --> 00:03.000\nHello <00:02.000>world\n"
        text = validate_parsed(parse_bytes("vtt", data))["text"]
        self.assertIn("[00:02.000]", text)
        self.assertNotIn("not a cue", text)

    def test_malformed_files_are_rejected_not_silently_skipped(self):
        samples = [
            ("vtt", b"WEBVTT\n\n00:02.000 --> 00:01.000\nWrong interval\n"),
            ("vtt", b"WEBVTT\n\n00:01.000 --> 00:02.000\n<script>bad</script>\n"),
            ("vtt", b"WEBVTT\n\n00:01.000 --> 00:02.000\n<b>unclosed\n"),
            ("vtt", b"WEBVTT\n\n00:01,000 --> 00:02,000\nwrong format\n"),
            ("vtt", b"WEBVTT\n\n00:01.000 --> 00:02.000\nokay\n\nbroken cue\n"),
            ("vtt", b"WEBVTT\n00:01.000 --> 00:02.000\nfirst\n\n00:03.000 --> 00:04.000\nsecond\n"),
            (
                "vtt",
                b"WEBVTT\n\nNOTE note\n00:01.000 --> 00:02.000\nlost\n\n00:03.000 --> 00:04.000\nsecond\n",
            ),
            ("vtt", b"WEBVTT\n\n00:01.000 --> 00:02.000\nfirst\n00:03.000 --> 00:04.000\nsecond\n"),
            ("srt", b"1\n00:00:01.000 --> 00:00:02.000\nwrong format\n"),
            ("srt", b"1\n00:00:01,000 --> 00:00:02,000\n\xff\n"),
        ]
        for ext, data in samples:
            with self.subTest(ext=ext, data=data), self.assertRaises((ValueError, UnicodeError)):
                parse(data, ext)

    def test_input_limit_and_file_type(self):
        self.assertEqual(inspect_file("CAPTIONS.VTT", VTT), "vtt")
        with self.assertRaises(HTTPException) as error:
            inspect_file("large.srt", b"x" * (MAX_INPUT + 1))
        self.assertEqual(error.exception.status_code, 413)


class CaptionUpload(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.ConnectorRegressions.asyncSetUp
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source
    telegram = fixture.ConnectorRegressions.telegram

    async def test_api_requires_rights_and_processes_caption(self):
        with patch.dict(os.environ, {"KNOWLY_FILE_ROOT": self.tmp.name + "/files"}):
            file = {"file": ("lesson.vtt", VTT, "text/vtt")}
            with patch("app.api_learning.parse_async", AsyncMock()) as parser:
                denied = await self.client.post("/api/documents", files=file)
                self.assertEqual(denied.status_code, 403, denied.text)
                self.assertEqual(
                    denied.json()["detail"]["code"], "CAPTION_RIGHTS_CONFIRMATION_REQUIRED"
                )
                parser.assert_not_awaited()
            uploaded = await self.client.post(
                "/api/documents", files=file, data={"confirmed_caption_rights": "true"}
            )
            self.assertEqual(uploaded.status_code, 201, uploaded.text)
            self.assertEqual(uploaded.json()["coverage"], "complete")
            preview = await self.client.get(uploaded.json()["preview_url"])
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertIn("00:00:01.000", preview.text)
            from app.db import db
            from app.sync import DocumentData, snapshot

            with db(read_only=True) as c:
                payload = snapshot(c, self.user, "document", uploaded.json()["id"])
            self.assertTrue(payload["preview"]["caption_rights_confirmed"])
            self.assertEqual(DocumentData.model_validate(payload).kind, "vtt")

    async def test_sync_accepts_confirmed_caption_and_preserves_original(self):
        from pydantic import ValidationError

        from app.documents import original
        from app.sync import DocumentData, Operation, receive

        parsed = parse_bytes("vtt", VTT)
        payload = {
            "name": "lesson.vtt",
            "kind": "vtt",
            "text": parsed["text"],
            "preview": {key: value for key, value in parsed.items() if key != "text"},
        }
        with self.assertRaises(ValidationError):
            DocumentData.model_validate(payload)
        payload["preview"]["caption_rights_confirmed"] = True
        ident = str(uuid4())
        payload["provenance"] = {
            "version": 1,
            "policy_revision": 1,
            "origins": [{"kind": "document", "id": ident, "scope": "source", "allowed": True}],
            "policies": [{"kind": "document", "id": ident, "scope": "agent", "allowed": True}],
        }
        op = Operation(
            id=uuid4(),
            entity_type="document",
            entity_id=ident,
            base_version=0,
            payload=payload,
            original_b64=base64.b64encode(VTT).decode(),
        )
        with patch.dict(
            os.environ,
            {
                "KNOWLY_FILE_ROOT": self.tmp.name + "/files",
                "KNOWLY_NODE_ROLE": "server",
                "KNOWLY_STORAGE": "local",
            },
        ):
            from fastapi import HTTPException

            invalid = op.model_copy(deep=True, update={"id": uuid4()})
            invalid.payload["preview"].pop("caption_rights_confirmed")
            with self.assertRaises(HTTPException) as error:
                await receive(self.user, invalid)
            self.assertEqual(error.exception.status_code, 422)
            result = await receive(self.user, op)
            self.assertEqual(result["status"], "accepted")
            self.assertEqual(await original(self.user, ident, "vtt"), VTT)

    async def test_miniapp_requires_rights(self):
        source, creds = await self.source("telegram", ["77"])
        token = signed(creds["bot_token"])
        url = f"/mini/{source}/document/upload"
        with patch.dict(os.environ, {"KNOWLY_FILE_ROOT": self.tmp.name + "/files"}):
            file = {"file": ("lesson.srt", SRT, "application/x-subrip")}
            denied = await self.client.post(url, data={"init_data": token}, files=file)
            self.assertEqual(denied.status_code, 403, denied.text)
            accepted = await self.client.post(
                url,
                data={
                    "init_data": token,
                    "confirmed_caption_rights": "true",
                    "index_document": "false",
                },
                files=file,
            )
            self.assertEqual(accepted.status_code, 201, accepted.text)

    async def test_telegram_caption_attachment_is_not_downloaded_without_confirmation(self):
        from app import worker

        source, _ = await self.source("telegram", ["77"])
        response = await self.client.post(
            f"/hooks/telegram/{source}",
            headers={"x-telegram-bot-api-secret-token": "s" * 32},
            json={
                "update_id": 44,
                "message": {
                    "message_id": 44,
                    "date": 1700000000,
                    "chat": {"id": 77, "type": "private"},
                    "from": {"id": 77},
                    "document": {"file_id": "fake", "file_name": "lesson.vtt"},
                },
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        job = worker.claim("work")
        self.assertEqual(job["kind"], "attachment")
        with (
            patch("app.connectors.download_attachment", AsyncMock()) as download,
            self.assertRaises(HTTPException) as error,
        ):
            await worker.dispatch(job)
        self.assertEqual(error.exception.detail["code"], "CAPTION_RIGHTS_CONFIRMATION_REQUIRED")
        download.assert_not_awaited()
