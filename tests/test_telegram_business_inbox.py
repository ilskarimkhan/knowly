"""Business review never grants access to a different owner or revoked source."""

import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.db import db
from app.provenance import retire_origin
from tests import test_telegram_business_ingest as fixture
from tests.test_miniapp import signed


class BusinessInboxTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.BusinessIngestTests.asyncSetUp
    asyncTearDown = fixture.BusinessIngestTests.asyncTearDown
    source = fixture.BusinessIngestTests.source
    provider = fixture.BusinessIngestTests.provider
    bind_and_rules = fixture.BusinessIngestTests.bind_and_rules
    post_hook = fixture.BusinessIngestTests.post_hook

    async def setup_message(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(source, [{"chat_id": "123", "topic": "study", "match_all": True}])
        response = await self.post_hook(
            source,
            creds,
            {
                "update_id": 1,
                "business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "message_id": 10,
                    "text": "private lesson text",
                    "from": {"id": 123},
                },
            },
        )
        self.assertEqual(response.json()["results"][0]["status"], "accepted")
        return source, creds, response.json()["results"][0]["id"]

    async def test_review_requires_explicit_selection_and_rechecks_revocation(self):
        source, creds, ident = await self.setup_message()
        base = f"/mini/{source}/telegram-business"
        init = signed(creds["bot_token"])
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}):
            listing = await self.client.post(base + "/inbox", json={"init_data": init})
            self.assertEqual(listing.status_code, 200, listing.text)
            self.assertEqual(listing.headers["cache-control"], "private, no-store")
            self.assertNotIn("private lesson text", listing.text)
            self.assertEqual([item["id"] for item in listing.json()["items"]], [ident])
            payload = {
                "init_data": init,
                "message_id": ident,
                "expected_version": listing.json()["version"],
            }
            selected = await self.client.post(base + "/message", json=payload)
            self.assertEqual(selected.json()["text"], "private lesson text")
            self.assertEqual(selected.headers["cache-control"], "private, no-store")
            foreign = await self.client.post(
                base + "/message", json={**payload, "init_data": signed(creds["bot_token"], uid=88)}
            )
            self.assertEqual(foreign.status_code, 403)
            self.assertNotIn("private lesson text", foreign.text)
            missing = await self.client.post(
                base + "/message", json={**payload, "message_id": str(uuid4())}
            )
            self.assertEqual(missing.status_code, 404)
            await self.client.put(
                f"/api/telegram-business/binding/{source}/rules",
                json={"expected_version": listing.json()["version"], "rules": []},
            )
            stale = await self.client.post(base + "/message", json=payload)
            self.assertEqual(stale.status_code, 409)
            self.assertNotIn("private lesson text", stale.text)
            empty = await self.client.post(base + "/inbox", json={"init_data": init})
            self.assertEqual(empty.json()["items"], [])

    async def test_opening_message_does_not_authorize_ai_extraction(self):
        from app.service import extract_message

        source, creds, ident = await self.setup_message()
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}):
            listing = await self.client.post(
                f"/mini/{source}/telegram-business/inbox",
                json={"init_data": signed(creds["bot_token"])},
            )
            selected = await self.client.post(
                f"/mini/{source}/telegram-business/message",
                json={
                    "init_data": signed(creds["bot_token"]),
                    "message_id": ident,
                    "expected_version": listing.json()["version"],
                },
            )
            self.assertEqual(selected.status_code, 200)
            with patch("app.service.ai.generate", new_callable=AsyncMock) as generate:
                self.assertEqual(await extract_message(self.user, ident), {"status": "discarded"})
                generate.assert_not_awaited()

    async def test_business_origin_cannot_inherit_bot_or_device_authorization(self):
        from app.provenance import allowed, source_allowed
        from app.service import extract_message

        source, _, ident = await self.setup_message()
        # The business counterpart can also happen to be a linked bot user.
        with db(write=True) as c:
            c.execute("UPDATE sources SET channels=? WHERE id=?", ('["77","123"]', source))
            c.execute(
                "UPDATE source_options SET agent_channels=? WHERE source_id=?",
                ('["77","123"]', source),
            )
            c.execute(
                "INSERT INTO origin_authorizations VALUES(?,?,?,?,?,?)",
                (self.user, "message", ident, "source", 1, 50),
            )
        origin = [{"kind": "message", "id": ident, "scope": "source"}]
        for role in ("device", "server"):
            with self.subTest(role=role), patch.dict(os.environ, {"KNOWLY_NODE_ROLE": role}):
                with db(read_only=True) as c:
                    self.assertTrue(source_allowed(c, self.user, source, "123", "source"))
                    self.assertFalse(allowed(c, self.user, origin))
                with patch("app.service.ai.generate", new_callable=AsyncMock) as generate:
                    self.assertEqual(
                        await extract_message(self.user, ident), {"status": "discarded"}
                    )
                    generate.assert_not_awaited()

    async def test_tombstone_and_flag_fail_closed(self):
        source, creds, ident = await self.setup_message()
        base = f"/mini/{source}/telegram-business"
        init = signed(creds["bot_token"])
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}):
            listing = await self.client.post(base + "/inbox", json={"init_data": init})
            with db(write=True) as c:
                user = c.execute("SELECT user_id FROM sources WHERE id=?", (source,)).fetchone()[
                    "user_id"
                ]
                retire_origin(c, user, "message", ident)
            selected = await self.client.post(
                base + "/message",
                json={
                    "init_data": init,
                    "message_id": ident,
                    "expected_version": listing.json()["version"],
                },
            )
            self.assertEqual(selected.status_code, 404)
            listing = await self.client.post(base + "/inbox", json={"init_data": init})
            self.assertEqual(listing.json()["items"], [])
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "0"}):
            self.assertEqual(
                (await self.client.post(base + "/inbox", json={"init_data": init})).status_code, 404
            )
