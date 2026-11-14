"""Tests for external integrations hardening: official webhooks without personal QR-AI.

Covers:
- Timing-safe signature and secret validation across Telegram, WhatsApp, Teams Graph, and Teams Bot.
- Replay protection & idempotent deduplication on duplicate webhooks.
- Tenant, account, and channel isolation across all three platforms.
- Revocation: disabling a source immediately discards incoming webhooks with zero background jobs.
- Transparent status API (/api/sources/{source_id}/status) and personal QR boundary guarantees.
"""

import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
import jwt
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa

from app.connectors import _BOT_KEYS
from app.db import db
from app.main import app


class ExternalIntegrationsHardeningTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.bot_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = str(uuid4())
        self.user_b = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "META_GRAPH_VERSION": "v23.0",
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user_b, hashlib.sha256(self.user_b.encode()).hexdigest()),
            )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("test-" + self.user, 12345)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )
        self.client_b = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("test-" + self.user_b, 12345)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user_b},
        )
        self.previous_bot_keys = _BOT_KEYS.copy()
        _BOT_KEYS.update(
            keys=[self.bot_public_key(self.bot_key, "bot-key-1")],
            expires=time.time() + 3600,
        )

    async def asyncTearDown(self):
        _BOT_KEYS.clear()
        _BOT_KEYS.update(self.previous_bot_keys)
        await self.client.aclose()
        await self.client_b.aclose()
        self.env.stop()
        self.tmp.cleanup()

    def bot_public_key(self, private, kid):
        key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
        key.update(kid=kid, endorsements=["msteams"])
        return key

    def bot_token(self, private, kid, client_id, service_url):
        return "Bearer " + jwt.encode(
            {
                "iss": "https://api.botframework.com",
                "aud": client_id,
                "exp": int(time.time() + 300),
                "nbf": int(time.time() - 1),
                "serviceurl": service_url,
            },
            private,
            algorithm="RS256",
            headers={"kid": kid},
        )

    async def create_configured_source(self, platform, channels=()):
        response = await self.client.post(
            "/api/sources",
            json={"platform": platform, "allowed_channels": list(channels)},
        )
        self.assertEqual(response.status_code, 201, response.text)
        source_id = response.json()["id"]

        if channels:
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET agent_channels=? WHERE source_id=?",
                    (json.dumps(list(channels)), source_id),
                )

        credentials = {
            "telegram": {
                "bot_token": "123456789:ABCdef-secret-token",
                "webhook_secret": "s" * 32,
            },
            "whatsapp": {
                "access_token": "wa-access-token-12345",
                "phone_number_id": "phone-12345",
                "app_secret": "wa-app-secret-67890",
                "verify_token": "v" * 32,
            },
            "ms_teams": {
                "tenant_id": "teams-tenant-12345",
                "client_id": "teams-client-67890",
                "client_secret": "teams-client-secret",
                "client_state": "c" * 32,
            },
        }[platform]

        cred_resp = await self.client.put(f"/api/sources/{source_id}/credentials", json=credentials)
        self.assertEqual(cred_resp.status_code, 200, cred_resp.text)
        return source_id, credentials

    # 1. Timing-Safe Signature and Secret Verification
    async def test_telegram_secret_token_timing_safe_validation(self):
        source_id, creds = await self.create_configured_source("telegram", ["100"])

        # Invalid secret token returns 401
        resp_invalid = await self.client.post(
            f"/hooks/telegram/{source_id}",
            headers={"x-telegram-bot-api-secret-token": "wrong-secret-token"},
            json={"update_id": 1, "message": {"message_id": 1, "chat": {"id": 100}, "text": "Hi"}},
        )
        self.assertEqual(resp_invalid.status_code, 401)
        self.assertIn("Invalid webhook secret", resp_invalid.text)

        # Missing secret token returns 401
        resp_missing = await self.client.post(
            f"/hooks/telegram/{source_id}",
            json={"update_id": 2, "message": {"message_id": 2, "chat": {"id": 100}, "text": "Hi"}},
        )
        self.assertEqual(resp_missing.status_code, 401)

        # Valid secret token succeeds with 200
        resp_valid = await self.client.post(
            f"/hooks/telegram/{source_id}",
            headers={"x-telegram-bot-api-secret-token": creds["webhook_secret"]},
            json={
                "update_id": 3,
                "message": {
                    "message_id": 3,
                    "date": int(time.time()),
                    "chat": {"id": 100, "type": "private"},
                    "from": {"id": 100},
                    "text": "Valid message",
                },
            },
        )
        self.assertEqual(resp_valid.status_code, 200, resp_valid.text)
        self.assertTrue(resp_valid.json()["ok"])

    async def test_whatsapp_hmac_sha256_timing_safe_validation(self):
        source_id, creds = await self.create_configured_source("whatsapp", ["999"])
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": creds["phone_number_id"]},
                                "messages": [
                                    {
                                        "id": "wa_msg_1",
                                        "from": "999",
                                        "type": "text",
                                        "text": {"body": "Hello WhatsApp"},
                                        "timestamp": str(int(time.time())),
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }
        raw_body = json.dumps(payload).encode()

        # Missing signature returns 401
        resp_missing = await self.client.post(
            f"/hooks/whatsapp/{source_id}",
            content=raw_body,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(resp_missing.status_code, 401)

        # Incorrect signature returns 401
        resp_invalid = await self.client.post(
            f"/hooks/whatsapp/{source_id}",
            content=raw_body,
            headers={
                "Content-Type": "application/json",
                "x-hub-signature-256": "sha256=invalid00000000000000000000000000000000000000000000000000000000",
            },
        )
        self.assertEqual(resp_invalid.status_code, 401)
        self.assertIn("Invalid webhook signature", resp_invalid.text)

        # Correct signature returns 200
        valid_sig = (
            "sha256=" + hmac.new(creds["app_secret"].encode(), raw_body, hashlib.sha256).hexdigest()
        )
        resp_valid = await self.client.post(
            f"/hooks/whatsapp/{source_id}",
            content=raw_body,
            headers={"Content-Type": "application/json", "x-hub-signature-256": valid_sig},
        )
        self.assertEqual(resp_valid.status_code, 200, resp_valid.text)
        self.assertTrue(resp_valid.json()["ok"])

    async def test_teams_graph_client_state_timing_safe_validation(self):
        source_id, creds = await self.create_configured_source("ms_teams", ["team1/chan1"])

        # Notification with invalid clientState raises 401
        invalid_payload = {
            "value": [
                {
                    "clientState": "wrong-client-state-0000000000000",
                    "resource": "teams('team1')/channels('chan1')/messages('msg1')",
                }
            ]
        }
        resp_invalid = await self.client.post(f"/hooks/ms_teams/{source_id}", json=invalid_payload)
        self.assertEqual(resp_invalid.status_code, 401)
        self.assertIn("Invalid client state", resp_invalid.text)

        # Notification with valid clientState is accepted
        valid_payload = {
            "value": [
                {
                    "clientState": creds["client_state"],
                    "resource": "teams('team1')/channels('chan1')/messages('msg1')",
                }
            ]
        }
        resp_valid = await self.client.post(f"/hooks/ms_teams/{source_id}", json=valid_payload)
        self.assertEqual(resp_valid.status_code, 200, resp_valid.text)
        self.assertEqual(resp_valid.json()["status"], "accepted")
        self.assertEqual(len(resp_valid.json()["job_ids"]), 1)

    async def test_teams_bot_jwt_and_tenant_validation(self):
        source_id, creds = await self.create_configured_source("ms_teams", ["conv-1"])
        service_url = "https://smba.trafficmanager.net/emea/"
        activity = {
            "id": "act-1",
            "type": "message",
            "channelId": "msteams",
            "serviceUrl": service_url,
            "conversation": {"id": "conv-1", "conversationType": "personal"},
            "timestamp": "2030-01-01T00:00:00Z",
            "text": "Hello bot",
            "channelData": {"tenant": {"id": creds["tenant_id"]}},
        }

        # Missing Authorization header -> 401
        resp_no_auth = await self.client.post(
            f"/hooks/teams-bot/{source_id}",
            json=activity,
        )
        self.assertEqual(resp_no_auth.status_code, 401)

        # Tenant mismatch in activity -> 401
        activity_wrong_tenant = dict(activity, channelData={"tenant": {"id": "other-tenant"}})
        token = self.bot_token(self.bot_key, "bot-key-1", creds["client_id"], service_url)
        resp_wrong_tenant = await self.client.post(
            f"/hooks/teams-bot/{source_id}",
            headers={"Authorization": token},
            json=activity_wrong_tenant,
        )
        self.assertEqual(resp_wrong_tenant.status_code, 401)

        # Valid activity and token -> 200
        resp_valid = await self.client.post(
            f"/hooks/teams-bot/{source_id}",
            headers={"Authorization": token},
            json=activity,
        )
        self.assertEqual(resp_valid.status_code, 200, resp_valid.text)

    # 2. Replay Protection & Idempotent Deduplication
    async def test_replay_protection_telegram_deduplication(self):
        source_id, creds = await self.create_configured_source("telegram", ["200"])
        update = {
            "update_id": 99991,
            "message": {
                "message_id": 555,
                "date": int(time.time()),
                "chat": {"id": 200, "type": "private"},
                "from": {"id": 200},
                "text": "Prepare task: Math homework",
            },
        }

        # First delivery: creates message and enqueues job
        first_resp = await self.client.post(
            f"/hooks/telegram/{source_id}",
            headers={"x-telegram-bot-api-secret-token": creds["webhook_secret"]},
            json=update,
        )
        self.assertEqual(first_resp.status_code, 200)
        self.assertEqual(first_resp.json()["results"][0]["status"], "accepted")
        message_id = first_resp.json()["results"][0]["id"]

        with db() as c:
            jobs_count_1 = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=?", (self.user,)
            ).fetchone()["n"]
            messages_count_1 = c.execute(
                "SELECT count(*) AS n FROM messages WHERE user_id=?", (self.user,)
            ).fetchone()["n"]

        # Replayed delivery: same update_id
        second_resp = await self.client.post(
            f"/hooks/telegram/{source_id}",
            headers={"x-telegram-bot-api-secret-token": creds["webhook_secret"]},
            json=update,
        )
        self.assertEqual(second_resp.status_code, 200)
        # Result indicates duplicate and preserves existing message id
        self.assertEqual(second_resp.json()["results"][0]["status"], "duplicate")
        self.assertEqual(second_resp.json()["results"][0]["id"], message_id)

        # Invariant: no second job or second message created
        with db() as c:
            jobs_count_2 = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=?", (self.user,)
            ).fetchone()["n"]
            messages_count_2 = c.execute(
                "SELECT count(*) AS n FROM messages WHERE user_id=?", (self.user,)
            ).fetchone()["n"]
        self.assertEqual(jobs_count_1, jobs_count_2)
        self.assertEqual(messages_count_1, messages_count_2)

    async def test_replay_protection_whatsapp_deduplication(self):
        source_id, creds = await self.create_configured_source("whatsapp", ["300"])
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": creds["phone_number_id"]},
                                "messages": [
                                    {
                                        "id": "wa_dedupe_test_001",
                                        "from": "300",
                                        "type": "text",
                                        "text": {"body": "Task from WhatsApp"},
                                        "timestamp": str(int(time.time())),
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }
        raw_body = json.dumps(payload).encode()
        sig = (
            "sha256=" + hmac.new(creds["app_secret"].encode(), raw_body, hashlib.sha256).hexdigest()
        )

        # First post
        first_resp = await self.client.post(
            f"/hooks/whatsapp/{source_id}",
            content=raw_body,
            headers={"Content-Type": "application/json", "x-hub-signature-256": sig},
        )
        self.assertEqual(first_resp.status_code, 200)
        self.assertEqual(first_resp.json()["results"][0]["status"], "accepted")
        orig_id = first_resp.json()["results"][0]["id"]

        # Duplicate post
        second_resp = await self.client.post(
            f"/hooks/whatsapp/{source_id}",
            content=raw_body,
            headers={"Content-Type": "application/json", "x-hub-signature-256": sig},
        )
        self.assertEqual(second_resp.status_code, 200)
        self.assertEqual(second_resp.json()["results"][0]["status"], "duplicate")
        self.assertEqual(second_resp.json()["results"][0]["id"], orig_id)

    async def test_replay_protection_teams_graph_deduplication(self):
        source_id, creds = await self.create_configured_source("ms_teams", ["team1/chan1"])
        payload = {
            "value": [
                {
                    "clientState": creds["client_state"],
                    "resource": "teams('team1')/channels('chan1')/messages('m_dedupe')",
                }
            ]
        }

        first_resp = await self.client.post(f"/hooks/ms_teams/{source_id}", json=payload)
        self.assertEqual(first_resp.status_code, 200)
        first_job = first_resp.json()["job_ids"][0]

        # Duplicate notification
        second_resp = await self.client.post(f"/hooks/ms_teams/{source_id}", json=payload)
        self.assertEqual(second_resp.status_code, 200)
        second_job = second_resp.json()["job_ids"][0]

        # Returns identical job id because of dedupe_key uniqueness in jobs table
        self.assertEqual(first_job, second_job)
        with db() as c:
            count = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=? AND kind='teams_fetch'",
                (self.user,),
            ).fetchone()["n"]
        self.assertEqual(count, 1)

    # 3. Tenant, Account & Channel Isolation
    async def test_whatsapp_different_phone_number_id_is_ignored(self):
        source_id, creds = await self.create_configured_source("whatsapp", ["400"])
        # Webhook contains a message directed to a different phone_number_id
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": "different-phone-number-id"},
                                "messages": [
                                    {
                                        "id": "wa_msg_diff_phone",
                                        "from": "400",
                                        "type": "text",
                                        "text": {"body": "Intruder message"},
                                        "timestamp": str(int(time.time())),
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }
        raw_body = json.dumps(payload).encode()
        sig = (
            "sha256=" + hmac.new(creds["app_secret"].encode(), raw_body, hashlib.sha256).hexdigest()
        )

        resp = await self.client.post(
            f"/hooks/whatsapp/{source_id}",
            content=raw_body,
            headers={"Content-Type": "application/json", "x-hub-signature-256": sig},
        )
        self.assertEqual(resp.status_code, 200)
        # Message was completely skipped
        self.assertEqual(resp.json()["results"], [])

    async def test_unauthorized_channel_discarded_across_platforms(self):
        # 1) WhatsApp unauthorized channel
        wa_source, wa_creds = await self.create_configured_source("whatsapp", ["allowed-wa"])
        wa_payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": wa_creds["phone_number_id"]},
                                "messages": [
                                    {
                                        "id": "wa_msg_unauth",
                                        "from": "unauthorized-wa-user",
                                        "type": "text",
                                        "text": {"body": "Spam"},
                                        "timestamp": str(int(time.time())),
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }
        wa_raw = json.dumps(wa_payload).encode()
        wa_sig = (
            "sha256="
            + hmac.new(wa_creds["app_secret"].encode(), wa_raw, hashlib.sha256).hexdigest()
        )
        wa_resp = await self.client.post(
            f"/hooks/whatsapp/{wa_source}",
            content=wa_raw,
            headers={"Content-Type": "application/json", "x-hub-signature-256": wa_sig},
        )
        self.assertEqual(wa_resp.status_code, 200)
        self.assertEqual(wa_resp.json()["results"][0]["status"], "discarded")

        # 2) Telegram unauthorized channel
        tg_source, tg_creds = await self.create_configured_source("telegram", ["555"])
        tg_resp = await self.client.post(
            f"/hooks/telegram/{tg_source}",
            headers={"x-telegram-bot-api-secret-token": tg_creds["webhook_secret"]},
            json={
                "update_id": 8881,
                "message": {
                    "message_id": 8881,
                    "date": int(time.time()),
                    "chat": {"id": 99999, "type": "private"},  # 99999 not in allowed_channels
                    "from": {"id": 99999},
                    "text": "Unauthorized chat message",
                },
            },
        )
        self.assertEqual(tg_resp.status_code, 200)
        self.assertEqual(tg_resp.json()["results"][0]["status"], "discarded")

        # 3) Teams Graph unauthorized channel
        teams_source, teams_creds = await self.create_configured_source(
            "ms_teams", ["team1/allowed_chan"]
        )
        teams_resp = await self.client.post(
            f"/hooks/ms_teams/{teams_source}",
            json={
                "value": [
                    {
                        "clientState": teams_creds["client_state"],
                        "resource": "teams('team1')/channels('unauthorized_chan')/messages('m1')",
                    }
                ]
            },
        )
        self.assertEqual(teams_resp.status_code, 200)
        # Not enqueued
        self.assertEqual(teams_resp.json()["job_ids"], [])

    async def test_cross_user_source_isolation(self):
        source_id, _ = await self.create_configured_source("telegram", ["100"])

        # User B cannot access User A's source
        resp_get = await self.client_b.get(f"/api/sources/{source_id}")
        self.assertEqual(resp_get.status_code, 404)

        # User B cannot access User A's source status
        resp_status = await self.client_b.get(f"/api/sources/{source_id}/status")
        self.assertEqual(resp_status.status_code, 404)

        # User B cannot update User A's source
        resp_update = await self.client_b.put(
            f"/api/sources/{source_id}",
            json={"allowed_channels": ["999"], "enabled": True},
        )
        self.assertEqual(resp_update.status_code, 404)

    # 4. Revocation & Disabling Guarantees
    async def test_revocation_disabling_source_stops_all_webhooks(self):
        # Setup telegram, whatsapp, teams sources
        tg_source, tg_creds = await self.create_configured_source("telegram", ["777"])
        wa_source, wa_creds = await self.create_configured_source("whatsapp", ["777"])
        teams_source, teams_creds = await self.create_configured_source("ms_teams", ["team1/chan1"])

        # Disable all three sources
        for s_id in (tg_source, wa_source, teams_source):
            up_resp = await self.client.put(
                f"/api/sources/{s_id}",
                json={
                    "allowed_channels": ["777" if s_id != teams_source else "team1/chan1"],
                    "enabled": False,
                },
            )
            self.assertEqual(up_resp.status_code, 200)

            # Check status endpoint reports disabled
            status_resp = await self.client.get(f"/api/sources/{s_id}/status")
            self.assertEqual(status_resp.status_code, 200)
            self.assertEqual(status_resp.json()["status"], "disabled")
            self.assertFalse(status_resp.json()["enabled"])

        # Telegram webhook is discarded immediately
        tg_resp = await self.client.post(
            f"/hooks/telegram/{tg_source}",
            headers={"x-telegram-bot-api-secret-token": tg_creds["webhook_secret"]},
            json={
                "update_id": 1234,
                "message": {
                    "message_id": 1234,
                    "date": int(time.time()),
                    "chat": {"id": 777, "type": "private"},
                    "from": {"id": 777},
                    "text": "Hello disabled source",
                },
            },
        )
        self.assertEqual(tg_resp.status_code, 200)
        self.assertEqual(tg_resp.json()["results"][0]["status"], "discarded")

        # WhatsApp webhook is discarded immediately
        wa_payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": wa_creds["phone_number_id"]},
                                "messages": [
                                    {
                                        "id": "wa_disabled_msg",
                                        "from": "777",
                                        "type": "text",
                                        "text": {"body": "Disabled WhatsApp"},
                                        "timestamp": str(int(time.time())),
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }
        wa_raw = json.dumps(wa_payload).encode()
        wa_sig = (
            "sha256="
            + hmac.new(wa_creds["app_secret"].encode(), wa_raw, hashlib.sha256).hexdigest()
        )
        wa_resp = await self.client.post(
            f"/hooks/whatsapp/{wa_source}",
            content=wa_raw,
            headers={"Content-Type": "application/json", "x-hub-signature-256": wa_sig},
        )
        self.assertEqual(wa_resp.status_code, 200)
        self.assertEqual(wa_resp.json()["results"][0]["status"], "discarded")

        # Teams Graph webhook is discarded with zero jobs enqueued
        teams_resp = await self.client.post(
            f"/hooks/ms_teams/{teams_source}",
            json={
                "value": [
                    {
                        "clientState": teams_creds["client_state"],
                        "resource": "teams('team1')/channels('chan1')/messages('m_dis')",
                    }
                ]
            },
        )
        self.assertEqual(teams_resp.status_code, 200)
        self.assertEqual(teams_resp.json()["status"], "discarded")
        self.assertEqual(teams_resp.json()["job_ids"], [])

        # Teams Bot webhook is discarded
        service_url = "https://smba.trafficmanager.net/emea/"
        bot_activity = {
            "id": "act-dis",
            "type": "message",
            "channelId": "msteams",
            "serviceUrl": service_url,
            "conversation": {"id": "team1/chan1", "conversationType": "personal"},
            "timestamp": "2030-01-01T00:00:00Z",
            "text": "Hello disabled bot",
            "channelData": {"tenant": {"id": teams_creds["tenant_id"]}},
        }
        token = self.bot_token(self.bot_key, "bot-key-1", teams_creds["client_id"], service_url)
        bot_resp = await self.client.post(
            f"/hooks/teams-bot/{teams_source}",
            headers={"Authorization": token},
            json=bot_activity,
        )
        self.assertEqual(bot_resp.status_code, 200)
        self.assertEqual(bot_resp.json()["status"], "discarded")

        # Invariant: no jobs were enqueued for disabled sources
        with db() as c:
            jobs_count = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=?", (self.user,)
            ).fetchone()["n"]
        self.assertEqual(jobs_count, 0)

    # 5. Transparent Status & Personal QR Boundary Guarantees
    async def test_source_status_endpoint_and_qr_boundaries(self):
        # 1. Source created without credentials -> credentials_missing
        create_resp = await self.client.post(
            "/api/sources",
            json={"platform": "telegram", "allowed_channels": ["ch1", "ch2"]},
        )
        source_id = create_resp.json()["id"]

        status_1 = (await self.client.get(f"/api/sources/{source_id}/status")).json()
        self.assertEqual(status_1["id"], source_id)
        self.assertEqual(status_1["platform"], "telegram")
        self.assertEqual(status_1["status"], "credentials_missing")
        self.assertFalse(status_1["credentials_configured"])
        self.assertTrue(status_1["enabled"])
        self.assertEqual(status_1["channels_count"], 2)
        self.assertEqual(status_1["webhook_path"], f"/hooks/telegram/{source_id}")
        self.assertEqual(status_1["qr_policy"]["personal_qr_connected_to_ai"], False)
        self.assertIn("Personal QR sessions", status_1["qr_policy"]["notice"])
        self.assertTrue(status_1["isolation"]["tenant_and_account_bound"])
        self.assertEqual(status_1["isolation"]["unauthorized_channels_policy"], "discarded")
        self.assertEqual(
            status_1["isolation"]["replay_protection"], "idempotent_event_deduplication"
        )
        self.assertEqual(status_1["isolation"]["signature_verification"], "enforced_timing_safe")

        # Also verify GET /api/sources/{source_id}
        source_info = (await self.client.get(f"/api/sources/{source_id}")).json()
        self.assertEqual(source_info["id"], source_id)
        self.assertEqual(source_info["platform"], "telegram")
        self.assertEqual(source_info["channels"], ["ch1", "ch2"])
        self.assertFalse(source_info["credentials_configured"])

        # 2. Add credentials -> ready
        await self.client.put(
            f"/api/sources/{source_id}/credentials",
            json={"bot_token": "123:test-token", "webhook_secret": "w" * 32},
        )
        status_2 = (await self.client.get(f"/api/sources/{source_id}/status")).json()
        self.assertEqual(status_2["status"], "ready")
        self.assertTrue(status_2["credentials_configured"])

        # 3. Disable -> disabled
        await self.client.put(
            f"/api/sources/{source_id}",
            json={"allowed_channels": ["ch1"], "enabled": False},
        )
        status_3 = (await self.client.get(f"/api/sources/{source_id}/status")).json()
        self.assertEqual(status_3["status"], "disabled")
        self.assertFalse(status_3["enabled"])
        self.assertEqual(status_3["channels_count"], 1)

    async def test_personal_telegram_no_ai_boundary_enforcement(self):
        # Personal QR experiment refuses connection if acknowledges_no_ai_or_cloud_sync is False
        from pydantic import ValidationError

        from app.api_personal import Login

        with self.assertRaises(ValidationError):
            Login(
                api_id=12345,
                api_hash="0123456789abcdef0123456789abcdef",
                acknowledges_personal_session=True,
                acknowledges_no_ai_or_cloud_sync=False,  # Must be strictly True
            )

        # Login requires loopback and KNOWLY_PERSONAL_QR_EXPERIMENT=1
        resp = await self.client.post(
            "/api/personal/telegram/login",
            json={
                "api_id": 12345,
                "api_hash": "0123456789abcdef0123456789abcdef",
                "acknowledges_personal_session": True,
                "acknowledges_no_ai_or_cloud_sync": True,
            },
        )
        # Without KNOWLY_PERSONAL_QR_EXPERIMENT=1, returns 404 disabled
        self.assertEqual(resp.status_code, 404)


if __name__ == "__main__":
    unittest.main()
