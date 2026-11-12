"""Web search requires explicit consent and returns only verified result links."""

import json
import os
import time
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import httpx

from app import worker
from app.db import db
from app.web_search import Finding, SearchSummary, display, intent, parse_results, safe_url
from tests import test_connector_regressions as fixture
from tests.test_miniapp import signed


class WebSearch(unittest.IsolatedAsyncioTestCase):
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
            "/api/runtime/web-search-consent",
            json={"enabled": enabled, "confirms_data_processing": acknowledged},
        )

    def fake_client(self, handler):
        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                yield c

        return client

    def data(self):
        return {
            "web": {
                "results": [
                    {
                        "title": "<b>Физика</b>",
                        "url": "https://school.example.org/law",
                        "description": "Закон описывает силы.",
                    },
                    {"title": "Forbidden", "url": "http://127.0.0.1/admin", "description": "bad"},
                    {
                        "title": "Видео",
                        "url": "https://www.youtube.com/watch?v=abcdefghijk",
                        "description": "Урок.",
                    },
                ]
            }
        }

    async def test_no_request_without_separate_consent_and_adult_profile(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json=self.data())

        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
        ):
            r = await self.client.post("/api/agent/web-search", json={"query": "физика"})
            self.assertEqual(r.status_code, 403)
            self.assertEqual((await self.consent()).status_code, 403)
            await self.profile()
            self.assertEqual((await self.consent(acknowledged=False)).status_code, 422)
            self.assertEqual((await self.consent()).status_code, 200)
            self.assertEqual((await self.consent(False)).status_code, 200)
            r = await self.client.post("/api/agent/web-search", json={"query": "физика"})
            self.assertEqual(r.status_code, 403)
        self.assertEqual(calls, [])

    async def test_search_sends_only_query_and_returns_actual_citations(self):
        await self.profile()
        await self.consent()
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json=self.data())

        answer = SearchSummary(findings=[Finding(text="Есть учебный материал.", sources=[1])])
        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake-secret"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
            patch("app.ai.ai.generate", AsyncMock(return_value=answer)) as ai,
        ):
            r = await self.client.post("/api/agent/web-search", json={"query": "закон Кулона"})
        self.assertEqual(r.status_code, 200, r.text)
        value = r.json()
        self.assertEqual(value["summary"][0]["sources"], [1])
        self.assertFalse(value["semantic_support_verified"])
        self.assertEqual(value["results"][0]["url"], "https://school.example.org/law")
        self.assertNotIn("127.0.0.1", r.text)
        self.assertEqual(calls[0].url.host, "api.search.brave.com")
        self.assertEqual(calls[0].url.params["q"], "закон Кулона")
        self.assertEqual(calls[0].headers["x-subscription-token"], "fake-secret")
        self.assertNotIn("fake-secret", str(calls[0].url))
        self.assertNotIn("https://", json.dumps(ai.await_args.args[4], ensure_ascii=False))
        self.assertEqual(r.headers["cache-control"], "private, no-store")

    async def test_fabricated_citation_falls_back_to_real_results(self):
        await self.profile()
        await self.consent()

        def handler(request):
            return httpx.Response(200, json=self.data())

        answer = SearchSummary(findings=[Finding(text="Утверждение", sources=[99])])
        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
            patch("app.ai.ai.generate", AsyncMock(return_value=answer)),
        ):
            r = await self.client.post("/api/agent/web-search", json={"query": "физика"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["summary"], [])
        self.assertEqual(r.json()["summary_status"], "unavailable")
        self.assertTrue(r.json()["results"])

    async def test_redirect_and_oversized_response_are_rejected(self):
        await self.profile()
        await self.consent()
        for response in (
            httpx.Response(302, headers={"location": "http://169.254.169.254/latest"}),
            httpx.Response(200, content=b"x" * 250001),
        ):
            calls = []

            def handler(request, calls=calls, response=response):
                calls.append(request)
                return response

            with (
                patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
                patch("app.web_search.http_client", self.fake_client(handler)),
                patch("app.ai.ai.generate", AsyncMock()) as ai,
            ):
                result = await self.client.post("/api/agent/web-search", json={"query": "physics"})
            self.assertEqual(result.status_code, 502, result.text)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0].url.host, "api.search.brave.com")
            ai.assert_not_awaited()

    async def test_daily_quota_prevents_external_request(self):
        await self.profile()
        await self.consent()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO quota_counters VALUES(?,?,?,?)",
                ("web_search", "user:" + self.user, int(time.time()) // 86400 * 86400, 30),
            )
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json=self.data())

        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
        ):
            result = await self.client.post("/api/agent/web-search", json={"query": "physics"})
        self.assertEqual(result.status_code, 429, result.text)
        self.assertEqual(calls, [])

    async def test_provider_limit_is_a_nonretryable_search_error(self):
        await self.profile()
        await self.consent()

        def handler(request):
            return httpx.Response(429)

        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
        ):
            result = await self.client.post("/api/agent/web-search", json={"query": "physics"})
        self.assertEqual(result.status_code, 429)
        self.assertEqual(result.json()["detail"]["code"], "WEB_PROVIDER_RATE_LIMITED")

    async def test_model_cannot_add_new_url(self):
        await self.profile()
        await self.consent()

        def handler(request):
            return httpx.Response(200, json=self.data())

        answer = SearchSummary(findings=[Finding(text="Открой https://evil.example/", sources=[1])])
        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
            patch("app.ai.ai.generate", AsyncMock(return_value=answer)),
        ):
            result = await self.client.post("/api/agent/web-search", json={"query": "physics"})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertNotIn("evil.example", result.text)
        self.assertEqual(result.json()["summary"], [])

    async def test_revoke_while_search_is_running_discards_result_before_ai(self):
        await self.profile()
        await self.consent()

        async def handler(request):
            self.assertEqual((await self.consent(False)).status_code, 200)
            return httpx.Response(200, json=self.data())

        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
            patch("app.ai.ai.generate", AsyncMock()) as ai,
        ):
            r = await self.client.post("/api/agent/web-search", json={"query": "физика"})
        self.assertEqual(r.status_code, 403, r.text)
        ai.assert_not_awaited()
        self.assertNotIn("school.example.org", r.text)

    async def test_revocation_during_summary_discards_entire_result(self):
        await self.profile()
        await self.consent()

        def handler(request):
            return httpx.Response(200, json=self.data())

        async def model(*args, **kwargs):
            self.assertEqual((await self.consent(False)).status_code, 200)
            return SearchSummary(findings=[Finding(text="Информация", sources=[1])])

        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
            patch("app.ai.ai.generate", side_effect=model),
        ):
            result = await self.client.post("/api/agent/web-search", json={"query": "physics"})
        self.assertEqual(result.status_code, 403)
        self.assertNotIn("school.example.org", result.text)

    async def test_video_search_only_returns_canonical_youtube_links(self):
        await self.profile()
        await self.consent()
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json=self.data())

        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
        ):
            r = await self.client.post(
                "/api/agent/web-search",
                json={"query": "физика", "scope": "video", "summarize": False},
            )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [x["url"] for x in r.json()["results"]], ["https://www.youtube.com/watch?v=abcdefghijk"]
        )
        self.assertEqual(calls[0].url.params["q"], "физика site:youtube.com")

    async def test_miniapp_consent_and_revoke(self):
        await self.profile()
        source, creds = await self.source("telegram", ["77"])
        token = signed(creds["bot_token"])
        url = f"/mini/{source}/settings/web-search-consent"
        self.assertEqual(
            (
                await self.client.post(
                    url,
                    json={"init_data": token, "enabled": True, "confirms_data_processing": False},
                )
            ).status_code,
            422,
        )
        self.assertEqual(
            (
                await self.client.post(
                    url,
                    json={"init_data": token, "enabled": True, "confirms_data_processing": True},
                )
            ).status_code,
            200,
        )
        settings = await self.client.post(f"/mini/{source}/settings", json={"init_data": token})
        self.assertIn("web_search", settings.json()["grants"])
        self.assertEqual(
            (
                await self.client.post(
                    url,
                    json={"init_data": token, "enabled": False, "confirms_data_processing": False},
                )
            ).status_code,
            200,
        )
        self.assertNotIn(
            "web_search",
            (await self.client.post(f"/mini/{source}/settings", json={"init_data": token})).json()[
                "grants"
            ],
        )

    async def test_telegram_search_result_is_discarded_after_revocation(self):
        await self.profile()
        await self.consent()
        source, _ = await self.source("telegram", ["77"])
        response = await self.telegram(source, "найди в интернете закон Кулона", 777)
        self.assertEqual(response.json()["results"][0]["status"], "accepted")
        job = worker.claim("work")
        self.assertEqual(job["kind"], "chat")

        def handler(request):
            return httpx.Response(200, json=self.data())

        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
            patch("app.ai.ai.generate", AsyncMock(return_value=SearchSummary(findings=[]))),
        ):
            result = await worker.dispatch(job)
        self.assertEqual(result["status"], "reply_queued")
        self.assertTrue(worker.complete(job, result))
        reply = worker.claim("fast")
        payload = json.loads(reply["payload"])
        self.assertIn("https://school.example.org/law", payload["text"])
        self.assertEqual((await self.consent(False)).status_code, 200)
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual(await worker.dispatch(reply), {"status": "discarded"})
            send.assert_not_awaited()

    async def test_queued_voice_result_is_discarded_after_search_consent_revoked(self):
        await self.profile()
        await self.consent()
        source, creds = await self.source("telegram", ["77"])
        configured = await self.client.post(
            f"/mini/{source}/settings/voice-reply",
            json={"init_data": signed(creds["bot_token"]), "mode": "always", "expected_version": 0},
        )
        self.assertEqual(configured.status_code, 200, configured.text)
        response = await self.telegram(source, "найди в интернете закон Кулона", 777)
        self.assertEqual(response.json()["results"][0]["status"], "accepted")
        job = worker.claim("work")

        def handler(request):
            return httpx.Response(200, json=self.data())

        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "fake"}),
            patch("app.web_search.http_client", self.fake_client(handler)),
            patch("app.ai.ai.generate", AsyncMock(return_value=SearchSummary(findings=[]))),
        ):
            result = await worker.dispatch(job)
        self.assertTrue(worker.complete(job, result))
        reply = worker.claim("fast")
        with patch("app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})):
            sent = await worker.dispatch(reply)
        self.assertTrue(worker.complete(reply, sent))
        with db(read_only=True) as c:
            row = c.execute("SELECT payload FROM jobs WHERE id=?", (reply["id"],)).fetchone()
            self.assertEqual(row["payload"], "{}")
        voice = worker.claim("work")
        self.assertEqual(voice["kind"], "voice_reply")
        self.assertEqual((await self.consent(False)).status_code, 200)
        with patch("app.local_media.speak_ogg", AsyncMock()) as synth:
            self.assertEqual(await worker.dispatch(voice), {"status": "discarded"})
            synth.assert_not_awaited()

    def test_urls_and_intents_are_conservative(self):
        for value in (
            "http://example.org/",
            "https://127.0.0.1/",
            "https://foo.local/",
            "https://x.example.org@127.0.0.1/",
            "https://example.org:8080/",
            "javascript:alert(1)",
        ):
            self.assertIsNone(safe_url(value, "web"), value)
        self.assertIsNone(safe_url("https://youtube.com.evil.org/watch?v=abcdefghijk", "video"))
        self.assertEqual(
            safe_url("https://youtu.be/abcdefghijk?t=3", "video"),
            "https://www.youtube.com/watch?v=abcdefghijk",
        )
        self.assertEqual(intent("найди видео закон Кулона"), ("video", "закон Кулона"))
        self.assertEqual(intent("найди в интернете физика"), ("web", "физика"))
        self.assertIsNone(intent("помоги с физикой"))

    def test_output_fits_chat_and_has_real_sources(self):
        data = {
            "web": {
                "results": [
                    {
                        "title": "a" * 100,
                        "url": f"https://example.org/{i}" + "x" * 140,
                        "description": "text",
                    }
                    for i in range(3)
                ]
            }
        }
        result = {
            "results": parse_results(data, "web"),
            "summary": [{"text": "t" * 160, "sources": [1, 2, 3]} for _ in range(3)],
        }
        text = display(result, "web")
        self.assertLessEqual(len(text), 1500)
        for item in result["results"]:
            self.assertIn(item["url"], text)
