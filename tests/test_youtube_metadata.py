"""YouTube metadata stays opt-in, scoped, bounded and outside AI processing."""

import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from app.youtube_metadata import parse, video_id
from tests import test_connector_regressions as fixture

ID = "abcdefghijk"
ITEM = {
    "id": ID,
    "snippet": {
        "title": "Учебный ролик",
        "channelTitle": "Канал",
        "publishedAt": "2026-01-01T00:00:00Z",
    },
    "contentDetails": {"duration": "PT2M10S", "caption": "true"},
    "status": {"privacyStatus": "public"},
}


class YouTubeMetadata(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.ConnectorRegressions.asyncSetUp
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown

    async def profile(self):
        response = await self.client.put(
            "/api/runtime/preferences",
            json={"mode": "cloud", "age_group": "adult", "country": "KZ"},
        )
        self.assertEqual(response.status_code, 200, response.text)

    async def consent(self, enabled=True, confirmed=True):
        return await self.client.put(
            "/api/runtime/youtube-metadata-consent",
            json={"enabled": enabled, "confirms_data_processing": confirmed},
        )

    def fake_client(self, handler):
        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                yield c

        return client

    async def test_disabled_and_consent_are_independent(self):
        await self.profile()
        self.assertEqual((await self.consent(confirmed=False)).status_code, 422)
        self.assertEqual((await self.consent()).status_code, 200)
        with patch("app.youtube_metadata.http_client") as client:
            response = await self.client.post("/api/agent/youtube-metadata", json={"url": ID})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "YOUTUBE_METADATA_DISABLED")
        client.assert_not_called()
        await self.consent(False)
        with (
            patch.dict(
                os.environ, {"KNOWLY_YOUTUBE_METADATA_ENABLED": "1", "YOUTUBE_DATA_API_KEY": "fake"}
            ),
            patch("app.youtube_metadata.http_client") as client,
        ):
            response = await self.client.post("/api/agent/youtube-metadata", json={"url": ID})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "YOUTUBE_CONSENT_REQUIRED")
        client.assert_not_called()

    async def test_api_sends_only_video_id_and_never_sends_metadata_to_ai(self):
        await self.profile()
        await self.consent()
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"items": [ITEM]})

        env = {"KNOWLY_YOUTUBE_METADATA_ENABLED": "1", "YOUTUBE_DATA_API_KEY": "fake-secret"}
        with (
            patch.dict(os.environ, env),
            patch("app.youtube_metadata.http_client", self.fake_client(handler)),
            patch("app.ai.ai.generate", AsyncMock()) as ai,
        ):
            response = await self.client.post(
                "/api/agent/youtube-metadata",
                json={"url": f"https://www.youtube.com/watch?v={ID}&tracking=private"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["title"], "Учебный ролик")
        self.assertTrue(response.json()["caption_available"])
        self.assertEqual(response.json()["url"], f"https://www.youtube.com/watch?v={ID}")
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertEqual(requests[0].url.host, "www.googleapis.com")
        self.assertEqual(requests[0].url.params["id"], ID)
        self.assertNotIn("tracking", str(requests[0].url))
        self.assertNotIn("fake-secret", str(requests[0].url))
        self.assertEqual(requests[0].headers["x-goog-api-key"], "fake-secret")
        ai.assert_not_awaited()

    async def test_revoke_during_request_discards_metadata(self):
        await self.profile()
        await self.consent()

        async def handler(request):
            self.assertEqual((await self.consent(False)).status_code, 200)
            return httpx.Response(200, json={"items": [ITEM]})

        env = {"KNOWLY_YOUTUBE_METADATA_ENABLED": "1", "YOUTUBE_DATA_API_KEY": "fake"}
        with (
            patch.dict(os.environ, env),
            patch("app.youtube_metadata.http_client", self.fake_client(handler)),
        ):
            response = await self.client.post("/api/agent/youtube-metadata", json={"url": ID})
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("Учебный ролик", response.text)

    async def test_redirect_and_large_reply_are_not_processed(self):
        await self.profile()
        await self.consent()
        for result in (
            httpx.Response(302, headers={"location": "http://127.0.0.1/"}),
            httpx.Response(200, content=b"x" * (64 * 1024 + 1)),
        ):
            requests = []

            def handler(request, result=result, requests=requests):
                requests.append(request)
                return result

            env = {"KNOWLY_YOUTUBE_METADATA_ENABLED": "1", "YOUTUBE_DATA_API_KEY": "fake"}
            with (
                patch.dict(os.environ, env),
                patch("app.youtube_metadata.http_client", self.fake_client(handler)),
            ):
                response = await self.client.post("/api/agent/youtube-metadata", json={"url": ID})
            self.assertEqual(response.status_code, 502)
            self.assertEqual(len(requests), 1)

    def test_only_known_youtube_urls_are_accepted(self):
        for value in (
            ID,
            f"https://youtu.be/{ID}?t=10",
            f"https://www.youtube.com/watch?v={ID}&x=secret",
            f"https://m.youtube.com/shorts/{ID}",
        ):
            self.assertEqual(video_id(value), ID)
        for value in (
            f"https://youtube.com.evil.org/watch?v={ID}",
            f"http://youtube.com/watch?v={ID}",
            f"https://user@youtube.com/watch?v={ID}",
            f"https://youtube.com/watch?v={ID}&v={ID}",
            "https://127.0.0.1/",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                video_id(value)

    def test_private_and_malformed_video_data_are_rejected(self):
        with self.assertRaises(HTTPException) as error:
            parse({"items": [{**ITEM, "status": {"privacyStatus": "private"}}]}, ID)
        self.assertEqual(error.exception.status_code, 404)
        for value in (
            {"items": [{**ITEM, "id": "differentxx"}]},
            {"items": [{**ITEM, "snippet": {**ITEM["snippet"], "title": "hidden\u202etext"}}]},
            {"items": "not a list"},
        ):
            with self.subTest(value=value), self.assertRaises(HTTPException):
                parse(value, ID)
