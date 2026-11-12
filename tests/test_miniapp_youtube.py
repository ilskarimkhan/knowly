"""The Telegram video lookup respects consent, binding and provider boundaries."""

import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx

from app.db import db
from tests import test_connector_regressions as fixtures
from tests.test_miniapp import signed


class MiniYoutube(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.ConnectorRegressions.asyncSetUp
    asyncTearDown = fixtures.ConnectorRegressions.asyncTearDown
    source = fixtures.ConnectorRegressions.source

    async def prepare(self):
        self.bot, credentials = await self.source("telegram", ["77"])
        self.token = signed(credentials["bot_token"])
        self.base = "/mini/" + self.bot
        with db(write=True) as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )

    async def consent(self, enabled=True, confirms=True, token=None):
        return await self.client.post(
            self.base + "/settings/youtube-metadata-consent",
            json={
                "init_data": token or self.token,
                "enabled": enabled,
                "confirms_data_processing": confirms,
            },
        )

    async def lookup(
        self, url="https://youtu.be/abcDEF_1234?feature=share", confirms=True, token=None
    ):
        return await self.client.post(
            self.base + "/youtube-metadata",
            json={"init_data": token or self.token, "url": url, "confirms_request": confirms},
        )

    def client_for(self, requests, mutation=None):
        @asynccontextmanager
        async def client():
            def handle(request):
                requests.append(request)
                if mutation:
                    mutation()
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": "abcDEF_1234",
                                "snippet": {
                                    "title": "Алгебра",
                                    "channelTitle": "Учитель",
                                    "publishedAt": "2026-01-02T12:00:00Z",
                                },
                                "contentDetails": {"duration": "PT3M5S", "caption": "true"},
                                "status": {"privacyStatus": "public"},
                            }
                        ]
                    },
                )

            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as value:
                yield value

        return client

    async def test_explicit_consent_lookup_and_revocation(self):
        await self.prepare()
        requests = []
        with (
            patch.dict(
                os.environ,
                {"KNOWLY_YOUTUBE_METADATA_ENABLED": "1", "YOUTUBE_DATA_API_KEY": "synthetic-key"},
            ),
            patch("app.youtube_metadata.http_client", self.client_for(requests)),
        ):
            settings = await self.client.post(
                self.base + "/settings", json={"init_data": self.token}
            )
            self.assertTrue(settings.json()["youtube_metadata_available"])
            self.assertNotIn("youtube_metadata", settings.json()["grants"])
            self.assertEqual((await self.lookup()).status_code, 403)
            self.assertEqual((await self.consent(confirms=False)).status_code, 422)
            self.assertEqual((await self.consent()).status_code, 200)
            self.assertEqual((await self.lookup(confirms=False)).status_code, 422)
            self.assertEqual(
                (await self.lookup(url="https://evil.example/watch?v=abcDEF_1234")).status_code, 422
            )
            self.assertEqual(
                (await self.lookup(token=signed("123:test-token", uid=88))).status_code, 403
            )
            self.assertEqual(requests, [])
            response = await self.lookup()
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "private, no-store")
            self.assertEqual(response.json()["title"], "Алгебра")
            self.assertEqual(response.json()["caption_available"], True)
            self.assertEqual(str(requests[0].url.host), "www.googleapis.com")
            self.assertEqual(requests[0].url.params["id"], "abcDEF_1234")
            self.assertNotIn("feature", str(requests[0].url))
            self.assertNotIn("synthetic-key", str(requests[0].url))
            self.assertEqual(requests[0].headers["x-goog-api-key"], "synthetic-key")
            self.assertEqual((await self.consent(False, False)).status_code, 200)
            self.assertEqual((await self.lookup()).status_code, 403)
            self.assertEqual(len(requests), 1)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM messages WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_revocation_during_request_hides_result(self):
        await self.prepare()
        requests = []

        def revoke():
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET agent_channels='[]' WHERE source_id=?", (self.bot,)
                )

        with (
            patch.dict(
                os.environ,
                {"KNOWLY_YOUTUBE_METADATA_ENABLED": "1", "YOUTUBE_DATA_API_KEY": "synthetic-key"},
            ),
            patch("app.youtube_metadata.http_client", self.client_for(requests, revoke)),
        ):
            self.assertEqual((await self.consent()).status_code, 200)
            response = await self.lookup()
            self.assertEqual(response.status_code, 403, response.text)
            self.assertNotIn("Алгебра", response.text)
            self.assertEqual(len(requests), 1)

    async def test_consent_revoked_in_flight_and_binding_revoked_before_request(self):
        await self.prepare()
        requests = []

        def revoke_consent():
            with db(write=True) as c:
                c.execute(
                    "DELETE FROM cloud_grants WHERE user_id=? AND provider='youtube' AND purpose='youtube_metadata'",
                    (self.user,),
                )

        @asynccontextmanager
        async def revoke_before_request():
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET agent_channels='[]' WHERE source_id=?", (self.bot,)
                )
            async with self.client_for(requests)() as client:
                yield client

        with patch.dict(
            os.environ, {"KNOWLY_YOUTUBE_METADATA_ENABLED": "1", "YOUTUBE_DATA_API_KEY": "key"}
        ):
            self.assertEqual((await self.consent()).status_code, 200)
            with patch(
                "app.youtube_metadata.http_client", self.client_for(requests, revoke_consent)
            ):
                response = await self.lookup()
                self.assertEqual(response.status_code, 403)
                self.assertNotIn("Алгебра", response.text)
                self.assertEqual(len(requests), 1)
            self.assertEqual((await self.consent()).status_code, 200)
            requests.clear()
            with patch("app.youtube_metadata.http_client", revoke_before_request):
                self.assertEqual((await self.lookup()).status_code, 403)
                self.assertEqual(requests, [])

    async def test_disabled_service_is_reported_and_foreign_user_cannot_grant(self):
        await self.prepare()
        with patch.dict(
            os.environ,
            {"KNOWLY_YOUTUBE_METADATA_ENABLED": "0", "YOUTUBE_DATA_API_KEY": "synthetic-key"},
        ):
            response = await self.client.post(
                self.base + "/settings", json={"init_data": self.token}
            )
            self.assertFalse(response.json()["youtube_metadata_available"])
            self.assertEqual(
                (await self.consent(token=signed("123:test-token", uid=88))).status_code, 403
            )
            self.assertEqual((await self.lookup()).status_code, 503)

    async def test_existing_bearer_endpoint_still_works(self):
        await self.prepare()
        requests = []
        with (
            patch.dict(
                os.environ, {"KNOWLY_YOUTUBE_METADATA_ENABLED": "1", "YOUTUBE_DATA_API_KEY": "key"}
            ),
            patch("app.youtube_metadata.http_client", self.client_for(requests)),
        ):
            self.assertEqual((await self.consent()).status_code, 200)
            response = await self.client.post(
                "/api/agent/youtube-metadata", json={"url": "https://youtu.be/abcDEF_1234"}
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["title"], "Алгебра")
            self.assertEqual(len(requests), 1)
