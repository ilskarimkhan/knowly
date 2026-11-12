"""Explicit web search through authorized WhatsApp and Teams agent chats."""

import json
import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from app import worker
from app.db import db
from app.models import Message
from app.service import ingest_message
from app.web_search import SearchRequest, perform
from tests import test_connector_regressions as fixture


class MultiPlatformWebSearch(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.ConnectorRegressions.asyncSetUp
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source

    async def prepare(self, platform):
        source, _ = await self.source(platform, ["private-1"])
        with db(write=True) as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
        return source

    async def consent(self, enabled):
        response = await self.client.put(
            "/api/runtime/web-search-consent",
            json={"enabled": enabled, "confirms_data_processing": enabled},
        )
        self.assertEqual(response.status_code, 200, response.text)

    def submit(self, source, event, text="Найди в интернете закон Кулона"):
        return ingest_message(
            source, Message(event_id=event, channel_id="private-1", text=text), self.user
        )

    def claim(self, lane, kind):
        job = worker.claim(lane)
        self.assertIsNotNone(job)
        self.assertEqual(job["kind"], kind)
        return job

    async def check_platform(self, platform):
        source = await self.prepare(platform)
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
            self.submit(source, "unconsented")
            job = self.claim("work", "chat")
            result = await worker.dispatch(job)
            self.assertTrue(worker.complete(job, result))
            self.assertEqual(requests, [])
            reply = self.claim("fast", "reply")
            self.assertIn("Разрешите", json.loads(reply["payload"])["text"])
            self.assertTrue(worker.complete(reply, {"status": "sent"}))

            await self.consent(True)
            self.submit(source, "consented")
            job = self.claim("work", "chat")
            result = await worker.dispatch(job)
            self.assertEqual(result["status"], "reply_queued")
            self.assertTrue(worker.complete(job, result))
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].url.params["q"], "закон Кулона")
            self.assertEqual(requests[0].url.params["safesearch"], "strict")
            reply = self.claim("fast", "reply")
            self.assertIn("web_search_guard", json.loads(reply["payload"]))
            with patch(
                "app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})
            ) as send:
                self.assertEqual((await worker.dispatch(reply))["status"], "sent")
                send.assert_awaited_once()
            self.assertTrue(worker.complete(reply, {"status": "sent"}))

            self.submit(source, "video", "Найди видео закон Кулона")
            job = self.claim("work", "chat")
            result = await worker.dispatch(job)
            self.assertTrue(worker.complete(job, result))
            self.assertEqual(requests[-1].url.params["q"], "закон Кулона site:youtube.com")
            reply = self.claim("fast", "reply")
            await self.consent(False)
            with patch("app.connectors.send_reply", AsyncMock()) as send:
                self.assertEqual((await worker.dispatch(reply))["status"], "discarded")
                send.assert_not_awaited()
            chat.assert_not_awaited()

    async def test_whatsapp_consent_and_revocation(self):
        await self.check_platform("whatsapp")

    async def test_teams_consent_and_revocation(self):
        await self.check_platform("ms_teams")

    async def test_removed_agent_channel_blocks_external_request(self):
        source = await self.prepare("whatsapp")
        await self.consent(True)
        message = self.submit(source, "removed")
        with db(write=True) as c:
            c.execute("UPDATE source_options SET agent_channels='[]' WHERE source_id=?", (source,))
        with (
            patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "synthetic"}),
            patch("app.web_search.http_client") as client,
            self.assertRaises(HTTPException) as error,
        ):
            await perform(
                self.user,
                SearchRequest(query="закон Кулона"),
                binding=(source, "private-1"),
                message_id=message["id"],
            )
        self.assertEqual(error.exception.status_code, 403)
        client.assert_not_called()
