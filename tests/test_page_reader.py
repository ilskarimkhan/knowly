"""Explicit page consent, bounded evidence, and revocation across delivery."""

import hashlib
import json
import time
import unittest
from unittest.mock import AsyncMock, patch

from app import worker
from app.db import db
from app.page_reader import PageFinding, PageSummary, intent
from tests import test_connector_regressions as fixture
from tests.test_miniapp import signed


class PageReader(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.ConnectorRegressions.asyncSetUp
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source
    telegram = fixture.ConnectorRegressions.telegram

    async def profile(self):
        r = await self.client.put(
            "/api/runtime/preferences",
            json={"mode": "cloud", "age_group": "adult", "country": "KZ"},
        )
        self.assertEqual(r.status_code, 200, r.text)

    async def consent(self, enabled=True, acknowledged=True):
        return await self.client.put(
            "/api/runtime/page-read-consent",
            json={"enabled": enabled, "confirms_data_processing": acknowledged},
        )

    async def page(self, url, guard):
        await guard()
        await guard()
        return {
            "url": "https://example.com/lesson",
            "title": "Урок",
            "text": "Закон описывает силу между зарядами.",
            "partial": False,
        }

    async def test_separate_consent_required_and_no_fetch_for_minors(self):
        with patch("app.page_fetch.fetch", AsyncMock()) as fetch:
            response = await self.client.post(
                "/api/agent/read-page", json={"url": "https://example.com/lesson"}
            )
            self.assertEqual(response.status_code, 403)
            self.assertEqual((await self.consent()).status_code, 403)
            await self.profile()
            self.assertEqual((await self.consent(acknowledged=False)).status_code, 422)
            fetch.assert_not_awaited()

    async def test_invalid_url_does_not_reach_network(self):
        await self.profile()
        await self.consent()
        with patch("app.page_fetch.fetch", AsyncMock()) as fetch:
            for url in (
                "http://example.com/a",
                "https://127.0.0.1/",
                "https://example.com/a?token=secret",
            ):
                response = await self.client.post("/api/agent/read-page", json={"url": url})
                self.assertEqual(response.status_code, 422, response.text)
            fetch.assert_not_awaited()

    async def test_host_quota_stops_network_before_fetch(self):
        await self.profile()
        await self.consent()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO quota_counters VALUES(?,?,?,?)",
                (
                    "page_read_host",
                    hashlib.sha256(b"example.com").hexdigest(),
                    int(time.time()) // 3600 * 3600,
                    6,
                ),
            )
        with patch("app.page_fetch.fetch", AsyncMock()) as fetch:
            response = await self.client.post(
                "/api/agent/read-page", json={"url": "https://example.com/lesson"}
            )
        self.assertEqual(response.status_code, 429)
        fetch.assert_not_awaited()

    async def test_page_summary_uses_exact_quote_and_private_response(self):
        await self.profile()
        await self.consent()
        result = PageSummary(
            findings=[
                PageFinding(text="Рассмотрено взаимодействие зарядов.", quote="силу между зарядами")
            ]
        )
        with (
            patch("app.page_fetch.fetch", side_effect=self.page),
            patch("app.ai.ai.generate", AsyncMock(return_value=result)) as ai,
        ):
            response = await self.client.post(
                "/api/agent/read-page", json={"url": "https://example.com/lesson"}
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["findings"][0]["quote"], "силу между зарядами")
        self.assertFalse(response.json()["semantic_support_verified"])
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertNotIn(
            "https://example.com", json.dumps(ai.await_args.args[4], ensure_ascii=False)
        )
        self.assertNotIn("guard", response.json())

    async def test_fabricated_quote_is_rejected_and_excerpt_remains(self):
        await self.profile()
        await self.consent()
        result = PageSummary(
            findings=[PageFinding(text="Вымышленный вывод", quote="Несуществующая цитата")]
        )
        with (
            patch("app.page_fetch.fetch", side_effect=self.page),
            patch("app.ai.ai.generate", AsyncMock(return_value=result)),
        ):
            response = await self.client.post(
                "/api/agent/read-page", json={"url": "https://example.com/lesson"}
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["findings"], [])
        self.assertEqual(response.json()["summary_status"], "unavailable")
        self.assertIn("силу", response.json()["excerpt"])

    async def test_revocation_during_fetch_prevents_ai_and_response(self):
        await self.profile()
        await self.consent()

        async def revoke(url, guard):
            await guard()
            self.assertEqual((await self.consent(False)).status_code, 200)
            await guard()

        with (
            patch("app.page_fetch.fetch", side_effect=revoke),
            patch("app.ai.ai.generate", AsyncMock()) as ai,
        ):
            response = await self.client.post(
                "/api/agent/read-page", json={"url": "https://example.com/lesson"}
            )
        self.assertEqual(response.status_code, 403, response.text)
        ai.assert_not_awaited()

    async def test_revocation_during_model_response_discards_result(self):
        await self.profile()
        await self.consent()

        async def model(*args, **kwargs):
            await self.consent(False)
            return PageSummary(findings=[PageFinding(text="Вывод", quote="силу между зарядами")])

        with (
            patch("app.page_fetch.fetch", side_effect=self.page),
            patch("app.ai.ai.generate", side_effect=model),
        ):
            response = await self.client.post(
                "/api/agent/read-page", json={"url": "https://example.com/lesson"}
            )
        self.assertEqual(response.status_code, 403, response.text)
        self.assertNotIn("силу", response.text)

    async def test_miniapp_consent_is_independent(self):
        await self.profile()
        source, creds = await self.source("telegram", ["77"])
        token = signed(creds["bot_token"])
        url = f"/mini/{source}/settings/page-read-consent"
        payload = {"init_data": token, "enabled": True, "confirms_data_processing": True}
        self.assertEqual((await self.client.post(url, json=payload)).status_code, 200)
        response = await self.client.post(f"/mini/{source}/settings", json={"init_data": token})
        self.assertIn("page_read", response.json()["grants"])
        self.assertNotIn("web_search", response.json()["grants"])
        self.assertEqual(
            (
                await self.client.post(
                    url, json={**payload, "enabled": False, "confirms_data_processing": False}
                )
            ).status_code,
            200,
        )
        self.assertNotIn(
            "page_read",
            (await self.client.post(f"/mini/{source}/settings", json={"init_data": token})).json()[
                "grants"
            ],
        )

    async def prepare_reply(self, source):
        response = await self.telegram(source, "прочитай https://example.com/lesson", 777)
        self.assertEqual(response.json()["results"][0]["status"], "accepted")
        job = worker.claim("work")
        with (
            patch("app.page_fetch.fetch", side_effect=self.page),
            patch("app.ai.ai.generate", AsyncMock(return_value=PageSummary(findings=[]))),
        ):
            result = await worker.dispatch(job)
        self.assertEqual(result["status"], "reply_queued")
        self.assertTrue(worker.complete(job, result))
        reply = worker.claim("fast")
        self.assertIn("https://example.com/lesson", json.loads(reply["payload"])["text"])
        return reply

    async def test_revoke_discards_pending_telegram_response(self):
        await self.profile()
        await self.consent()
        source, _ = await self.source("telegram", ["77"])
        reply = await self.prepare_reply(source)
        self.assertEqual((await self.consent(False)).status_code, 200)
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual(await worker.dispatch(reply), {"status": "discarded"})
            send.assert_not_awaited()

    async def test_voice_and_reply_payload_respect_revocation(self):
        await self.profile()
        await self.consent()
        source, creds = await self.source("telegram", ["77"])
        response = await self.client.post(
            f"/mini/{source}/settings/voice-reply",
            json={"init_data": signed(creds["bot_token"]), "mode": "always", "expected_version": 0},
        )
        self.assertEqual(response.status_code, 200, response.text)
        reply = await self.prepare_reply(source)
        with patch("app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})):
            sent = await worker.dispatch(reply)
        self.assertTrue(worker.complete(reply, sent))
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT payload FROM jobs WHERE id=?", (reply["id"],)).fetchone()[
                    "payload"
                ],
                "{}",
            )
        voice = worker.claim("work")
        self.assertEqual(voice["kind"], "voice_reply")
        await self.consent(False)
        with patch("app.local_media.speak_ogg", AsyncMock()) as synth:
            self.assertEqual(await worker.dispatch(voice), {"status": "discarded"})
            synth.assert_not_awaited()

    def test_intent_is_explicit(self):
        self.assertEqual(intent("прочитай https://example.com/page"), "https://example.com/page")
        self.assertEqual(
            intent("разбери статью https://example.com/page"), "https://example.com/page"
        )
        self.assertEqual(intent("/read http://example.com/page"), "http://example.com/page")
        self.assertIsNone(intent("прочитай это"))
