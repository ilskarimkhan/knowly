"""Configuration remains isolated and cannot activate message ingestion."""

import asyncio
import hashlib
import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.db import db
from tests import test_telegram_business_preview as fixture


class BusinessBinding(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.BusinessPreview.asyncSetUp
    asyncTearDown = fixture.BusinessPreview.asyncTearDown
    source = fixture.BusinessPreview.source
    provider = fixture.BusinessPreview.provider

    async def test_disabling_source_during_provider_lookup_does_not_create_binding(self):
        source, _ = await self.source("telegram", ["77"])

        async def revoke_during_lookup(*args, **kwargs):
            with db(write=True) as c:
                c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (source,))
            return self.provider(id="private-connection-id")

        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch("app.connectors.request_json", side_effect=revoke_during_lookup),
        ):
            result = await self.client.post(
                "/api/telegram-business/binding",
                json={
                    "source_id": source,
                    "connection_id": "private-connection-id",
                    "expected_version": 0,
                    "acknowledges_no_monitoring": True,
                },
            )
        self.assertEqual(result.status_code, 403)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT source_id FROM telegram_business_bindings WHERE source_id=?", (source,)
                ).fetchone()
            )

    async def bind(self, source, version=0):
        with patch("app.connectors.request_json", AsyncMock(return_value=self.provider())):
            return await self.client.post(
                "/api/telegram-business/binding",
                json={
                    "source_id": source,
                    "connection_id": "private-connection-id",
                    "expected_version": version,
                    "acknowledges_no_monitoring": True,
                },
            )

    async def test_owner_scoped_encrypted_settings_version_and_revocation(self):
        source, _ = await self.source("telegram", ["77"])
        provider = self.provider(id="private-connection-id")
        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch("app.connectors.request_json", AsyncMock(return_value=provider)),
        ):
            created = await self.client.post(
                "/api/telegram-business/binding",
                json={
                    "source_id": source,
                    "connection_id": "private-connection-id",
                    "expected_version": 0,
                    "acknowledges_no_monitoring": True,
                },
            )
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["status"], "configured_not_monitoring")
        self.assertFalse(created.json()["chat_ingestion_enabled"])
        self.assertFalse(created.json()["provider_chat_access_verified"])
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT * FROM telegram_business_bindings WHERE source_id=?", (source,)
            ).fetchone()
            self.assertNotIn("private-connection-id", row["connection_cipher"])
            self.assertNotIn("алгебра", row["rules_cipher"])
        body = {
            "expected_version": 1,
            "rules": [
                {"chat_id": "123", "topic": "study", "include": ["алгебра"], "exclude": ["спойлер"]}
            ],
        }
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}):
            saved = await self.client.put(
                f"/api/telegram-business/binding/{source}/rules", json=body
            )
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(saved.json()["version"], 2)
            stale = await self.client.put(
                f"/api/telegram-business/binding/{source}/rules", json=body
            )
            self.assertEqual(stale.status_code, 409)
            invalid = {
                "expected_version": 2,
                "rules": [{"chat_id": "0123", "topic": "study", "match_all": True}],
            }
            self.assertEqual(
                (
                    await self.client.put(
                        f"/api/telegram-business/binding/{source}/rules", json=invalid
                    )
                ).status_code,
                422,
            )
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT rules_cipher FROM telegram_business_bindings WHERE source_id=?", (source,)
            ).fetchone()
            self.assertNotIn("алгебра", row["rules_cipher"])
        shown = await self.client.get(f"/api/telegram-business/binding/{source}")
        self.assertEqual(shown.status_code, 200)
        self.assertEqual(shown.headers["cache-control"], "no-store")
        self.assertEqual(shown.json()["rules"][0]["topic"], "study")
        foreign = await self.client.get(f"/api/telegram-business/binding/{uuid4()}")
        self.assertEqual(foreign.status_code, 404)
        other, token = str(uuid4()), "other-user-token"
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)", (other, hashlib.sha256(token.encode()).hexdigest())
            )
        self.assertEqual(
            (
                await self.client.get(
                    f"/api/telegram-business/binding/{source}",
                    headers={"Authorization": "Bearer " + token},
                )
            ).status_code,
            404,
        )
        revoked = await self.client.post(
            f"/api/telegram-business/binding/{source}/revoke", json={"expected_version": 2}
        )
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(revoked.json()["version"], 3)
        self.assertEqual(revoked.json()["status"], "revoked")
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT * FROM telegram_business_bindings WHERE source_id=?", (source,)
            ).fetchone()
            self.assertEqual(row["connection_cipher"], "")
            self.assertEqual(row["rules_cipher"], "")
        self.assertNotIn(
            "rules", (await self.client.get(f"/api/telegram-business/binding/{source}")).json()
        )
        self.assertEqual(
            (
                await self.client.post(
                    f"/api/telegram-business/binding/{source}/revoke", json={"expected_version": 2}
                )
            ).status_code,
            409,
        )

    async def test_disabled_source_and_secret_rotation_revoke_permanently(self):
        for action in ("disable", "rotate", "unlink"):
            with self.subTest(action=action):
                source, credentials = await self.source("telegram", ["77"])
                with (
                    patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
                    patch(
                        "app.connectors.request_json",
                        AsyncMock(return_value=self.provider(id="private-connection-id")),
                    ),
                ):
                    result = await self.client.post(
                        "/api/telegram-business/binding",
                        json={
                            "source_id": source,
                            "connection_id": "private-connection-id",
                            "expected_version": 0,
                            "acknowledges_no_monitoring": True,
                        },
                    )
                self.assertEqual(result.status_code, 200, result.text)
                if action == "rotate":
                    response = await self.client.put(
                        f"/api/sources/{source}/credentials", json=credentials
                    )
                else:
                    response = await self.client.put(
                        f"/api/sources/{source}",
                        json={
                            "allowed_channels": [] if action == "unlink" else ["77"],
                            "enabled": action != "disable",
                        },
                    )
                self.assertEqual(response.status_code, 200, response.text)
                result = await self.client.get(f"/api/telegram-business/binding/{source}")
                self.assertEqual(result.json()["status"], "revoked")
                self.assertEqual(result.json()["version"], 2)
                if action == "disable":
                    await self.client.put(
                        f"/api/sources/{source}", json={"allowed_channels": ["77"], "enabled": True}
                    )
                    self.assertEqual(
                        (await self.client.get(f"/api/telegram-business/binding/{source}")).json()[
                            "status"
                        ],
                        "revoked",
                    )

    async def test_concurrent_rule_saves_cannot_overwrite_same_version(self):
        source, _ = await self.source("telegram", ["77"])
        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch(
                "app.connectors.request_json",
                AsyncMock(return_value=self.provider(id="private-connection-id")),
            ),
        ):
            response = await self.client.post(
                "/api/telegram-business/binding",
                json={
                    "source_id": source,
                    "connection_id": "private-connection-id",
                    "expected_version": 0,
                    "acknowledges_no_monitoring": True,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            url = f"/api/telegram-business/binding/{source}/rules"
            first = {
                "expected_version": 1,
                "rules": [{"chat_id": "101", "topic": "study", "match_all": True}],
            }
            second = {
                "expected_version": 1,
                "rules": [{"chat_id": "102", "topic": "work", "match_all": True}],
            }
            results = await asyncio.gather(
                self.client.put(url, json=first), self.client.put(url, json=second)
            )
        self.assertEqual(sorted(response.status_code for response in results), [200, 409])
        saved = (await self.client.get(f"/api/telegram-business/binding/{source}")).json()
        self.assertEqual(saved["version"], 2)
        self.assertIn(saved["rules"][0]["chat_id"], {"101", "102"})
