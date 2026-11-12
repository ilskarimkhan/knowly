"""Read-only ownership preflight, exercised with a mocked Telegram API."""

import json
import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.db import db
from tests import test_connector_regressions as fixture


class BusinessPreview(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.ConnectorRegressions.asyncSetUp
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source

    def provider(self, **changes):
        value = {
            "id": "connection-1",
            "user": {"id": 77, "first_name": "Private"},
            "user_chat_id": 77,
            "is_enabled": True,
            "rights": {"can_reply": True, "can_read_messages": False},
        }
        value.update(changes)
        return {"ok": True, "result": value}

    async def preview(self, source, connection="connection-1"):
        return await self.client.post(
            "/api/telegram-business/connection-preview",
            json={"source_id": source, "connection_id": connection},
        )

    async def test_feature_disabled_and_non_owner_never_call_provider(self):
        source, _ = await self.source("telegram", ["77"])
        other, foreign = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute("INSERT INTO users VALUES(?,?)", (other, "other-test-token-hash"))
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (foreign, other, "telegram", "[]"))
        with patch("app.connectors.request_json", AsyncMock()) as provider:
            self.assertEqual((await self.preview(source)).status_code, 404)
            with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}):
                self.assertEqual((await self.preview(str(uuid4()))).status_code, 404)
                self.assertEqual((await self.preview(foreign)).status_code, 404)
            provider.assert_not_awaited()

    async def test_verified_owner_gets_only_read_only_status(self):
        source, _ = await self.source("telegram", ["77"])
        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch(
                "app.connectors.request_json", AsyncMock(return_value=self.provider())
            ) as provider,
        ):
            response = await self.preview(source)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            provider.await_args.kwargs["json"], {"business_connection_id": "connection-1"}
        )
        result = response.json()
        self.assertTrue(result["verified_owner"])
        self.assertTrue(result["can_reply"])
        self.assertFalse(result["can_mark_messages_read"])
        self.assertFalse(result["chat_ingestion_enabled"])
        self.assertFalse(result["chat_selection_available"])
        self.assertNotIn("Private", response.text)
        self.assertNotIn("test-token", response.text)

    async def test_mismatched_owner_identity_and_connection_are_rejected(self):
        source, _ = await self.source("telegram", ["77"])
        for data in (
            self.provider(user_chat_id=88),
            self.provider(user={"id": 88}),
            self.provider(id="wrong"),
        ):
            with (
                self.subTest(data=data),
                patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
                patch("app.connectors.request_json", AsyncMock(return_value=data)),
            ):
                self.assertEqual((await self.preview(source)).status_code, 403)

    async def test_revoked_provider_connection_is_reported_without_enabling_access(self):
        source, _ = await self.source("telegram", ["77"])
        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch(
                "app.connectors.request_json",
                AsyncMock(return_value=self.provider(is_enabled=False)),
            ),
        ):
            response = await self.preview(source)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["provider_enabled"])
        self.assertFalse(response.json()["chat_ingestion_enabled"])

    async def test_malformed_provider_response_fails_closed(self):
        source, _ = await self.source("telegram", ["77"])
        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch(
                "app.connectors.request_json",
                AsyncMock(return_value={"ok": True, "result": {"id": "connection-1"}}),
            ),
        ):
            self.assertEqual((await self.preview(source)).status_code, 502)

    async def test_revocation_during_lookup_prevents_disclosure(self):
        source, _ = await self.source("telegram", ["77"])

        async def revoked(*args, **kwargs):
            with db(write=True) as c:
                c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (source,))
            return self.provider()

        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch("app.connectors.request_json", side_effect=revoked),
        ):
            self.assertEqual((await self.preview(source)).status_code, 403)

    async def test_network_disabled_during_lookup_prevents_disclosure(self):
        source, _ = await self.source("telegram", ["77"])

        async def go_local(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                    (self.user, "local", "adult", "KZ"),
                )
            return self.provider()

        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch("app.connectors.request_json", side_effect=go_local),
        ):
            self.assertEqual((await self.preview(source)).status_code, 403)

    async def test_secret_rotation_and_unlink_during_lookup_are_rechecked(self):
        source, _ = await self.source("telegram", ["77"])

        async def unlink(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET agent_channels=? WHERE source_id=?",
                    (json.dumps([]), source),
                )
            return self.provider()

        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch("app.connectors.request_json", side_effect=unlink),
        ):
            self.assertEqual((await self.preview(source)).status_code, 403)
        source2, _ = await self.source("telegram", ["77"])

        async def rotate(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_secrets SET ciphertext=? WHERE source_id=?",
                    ("replaced", source2),
                )
            return self.provider()

        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch("app.connectors.request_json", side_effect=rotate),
        ):
            self.assertEqual((await self.preview(source2)).status_code, 409)
