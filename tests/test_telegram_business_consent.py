"""Experimental consent is owner-scoped, time-bounded and never starts collection."""

import asyncio
import hashlib
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.db import db
from tests import test_telegram_business_ingest as fixture
from tests.test_miniapp import signed


class BusinessConsentTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.BusinessIngestTests.asyncSetUp
    asyncTearDown = fixture.BusinessIngestTests.asyncTearDown
    source = fixture.BusinessIngestTests.source
    provider = fixture.BusinessIngestTests.provider
    bind_and_rules = fixture.BusinessIngestTests.bind_and_rules
    post_hook = fixture.BusinessIngestTests.post_hook

    async def setup_binding(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(source, [{"chat_id": "123", "topic": "study", "match_all": True}])
        return source, creds

    def payload(self, binding=2, version=0):
        return {
            "expected_binding_version": binding,
            "expected_version": version,
            "duration_hours": 24,
            "retention_hours": 12,
            "acknowledges_scope": True,
            "acknowledges_not_active": True,
        }

    async def test_feature_gate_and_real_acknowledgement(self):
        source, creds = await self.setup_binding()
        url = f"/api/telegram-business/binding/{source}/collection-consent"
        self.assertEqual((await self.client.get(url)).status_code, 404)
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_CONSENT_PREVIEW": "1"}):
            self.assertEqual((await self.client.get(url)).json()["status"], "not_granted")
            for key, value in [
                ("acknowledges_scope", 1),
                ("acknowledges_not_active", False),
                ("retention_hours", 0),
            ]:
                bad = {**self.payload(), key: value}
                self.assertEqual((await self.client.put(url, json=bad)).status_code, 422)
            result = await self.client.put(url, json=self.payload())
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.headers["cache-control"], "private, no-store")
            self.assertEqual(result.json()["status"], "recorded")
            self.assertFalse(result.json()["collection_enabled"])
            self.assertEqual((await self.client.put(url, json=self.payload())).status_code, 409)
            with patch("app.telegram_business_ingest._collection_permitted", return_value=False):
                event = {
                    "update_id": 1,
                    "business_message": {
                        "business_connection_id": "private-conn-1",
                        "chat": {"id": 123, "type": "private"},
                        "message_id": 9,
                        "text": "secret",
                        "from": {"id": 123},
                    },
                }
                self.assertEqual(
                    (await self.post_hook(source, creds, event)).json()["results"][0]["status"],
                    "collection_disabled",
                )

    async def test_expiry_rules_and_other_owner(self):
        source, _ = await self.setup_binding()
        url = f"/api/telegram-business/binding/{source}/collection-consent"
        with patch.dict(
            os.environ,
            {
                "KNOWLY_TELEGRAM_BUSINESS_CONSENT_PREVIEW": "1",
                "KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1",
            },
        ):
            with patch("app.telegram_business_consent.time.time", return_value=1000):
                created = await self.client.put(url, json=self.payload())
            self.assertEqual(created.status_code, 200, created.text)
            with patch("app.telegram_business_consent.time.time", return_value=1000 + 24 * 3600):
                self.assertEqual((await self.client.get(url)).json()["status"], "expired")
            stranger = str(uuid4())
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (stranger, hashlib.sha256(stranger.encode()).hexdigest()),
                )
            foreign = await self.client.get(url, headers={"Authorization": "Bearer " + stranger})
            self.assertEqual(foreign.status_code, 404)
            changed = await self.client.put(
                f"/api/telegram-business/binding/{source}/rules",
                json={
                    "expected_version": 2,
                    "rules": [{"chat_id": "123", "topic": "work", "match_all": True}],
                },
            )
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertEqual((await self.client.get(url)).json()["status"], "settings_changed")
            self.assertEqual(
                (await self.client.put(url, json=self.payload(binding=2, version=1))).status_code,
                409,
            )
            renewed = await self.client.put(url, json=self.payload(binding=3, version=1))
            self.assertEqual(renewed.json()["version"], 2)

    async def test_concurrent_rule_change_cannot_leave_valid_old_consent(self):
        source, _ = await self.setup_binding()
        consent_url = f"/api/telegram-business/binding/{source}/collection-consent"
        rules_url = f"/api/telegram-business/binding/{source}/rules"
        with patch.dict(
            os.environ,
            {
                "KNOWLY_TELEGRAM_BUSINESS_CONSENT_PREVIEW": "1",
                "KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1",
            },
        ):
            grant, rules = await asyncio.gather(
                self.client.put(consent_url, json=self.payload()),
                self.client.put(
                    rules_url,
                    json={
                        "expected_version": 2,
                        "rules": [{"chat_id": "123", "topic": "work", "match_all": True}],
                    },
                ),
            )
            self.assertEqual(rules.status_code, 200, rules.text)
            self.assertIn(grant.status_code, (200, 409), grant.text)
            status = (await self.client.get(consent_url)).json()["status"]
            self.assertIn(status, ("not_granted", "settings_changed"))

    async def test_other_linked_bot_user_cannot_change_business_consent(self):
        source, creds = await self.source("telegram", ["77", "88"])
        await self.bind_and_rules(source, [{"chat_id": "123", "topic": "study", "match_all": True}])
        url = f"/mini/{source}/telegram-business/collection-consent"
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_CONSENT_PREVIEW": "1"}):
            other = signed(creds["bot_token"], uid=88)
            self.assertEqual(
                (await self.client.post(url, json={"init_data": other})).status_code, 403
            )
            denied = await self.client.post(
                url + "/grant", json={**self.payload(), "init_data": other}
            )
            self.assertEqual(denied.status_code, 403)
            owner = signed(creds["bot_token"], uid=77)
            granted = await self.client.post(
                url + "/grant", json={**self.payload(), "init_data": owner}
            )
            self.assertEqual(granted.status_code, 200, granted.text)
            revoked = await self.client.post(
                url + "/revoke", json={"init_data": other, "expected_version": 1}
            )
            self.assertEqual(revoked.status_code, 403)
            self.assertEqual(
                (await self.client.post(url, json={"init_data": owner})).json()["status"],
                "recorded",
            )

    async def test_miniapp_owner_revoke_removes_historical_messages(self):
        source, creds = await self.setup_binding()
        event = {
            "update_id": 1,
            "business_message": {
                "business_connection_id": "private-conn-1",
                "chat": {"id": 123, "type": "private"},
                "message_id": 9,
                "text": "private",
                "from": {"id": 123},
            },
        }
        ingested = await self.post_hook(source, creds, event)
        ident = ingested.json()["results"][0]["id"]
        url = f"/mini/{source}/telegram-business/collection-consent"
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_CONSENT_PREVIEW": "1"}):
            init = signed(creds["bot_token"])
            grant = await self.client.post(
                url + "/grant", json={**self.payload(), "init_data": init}
            )
            self.assertEqual(grant.status_code, 200, grant.text)
            other = await self.client.post(
                url, json={"init_data": signed(creds["bot_token"], uid=88)}
            )
            self.assertEqual(other.status_code, 403)
            stale = await self.client.post(
                url + "/revoke", json={"init_data": init, "expected_version": 2}
            )
            self.assertEqual(stale.status_code, 409)
            revoked = await self.client.post(
                url + "/revoke", json={"init_data": init, "expected_version": 1}
            )
            self.assertEqual(revoked.status_code, 200, revoked.text)
            self.assertEqual(revoked.json()["status"], "revoked")
            with db(read_only=True) as c:
                self.assertIsNone(
                    c.execute("SELECT id FROM messages WHERE id=?", (ident,)).fetchone()
                )
                self.assertIsNotNone(
                    c.execute(
                        "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='message' AND origin_id=?",
                        (self.user, ident),
                    ).fetchone()
                )
