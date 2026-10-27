import asyncio
import hashlib
import hmac
import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app import api_hooks, security
from app.db import db
from app.main import app
from app.security import encrypt


class IngressLiveness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()
        self.sources = {platform: str(uuid4()) for platform in ("telegram", "whatsapp", "ms_teams")}
        self.creds = {
            "telegram": {"bot_token": "123:test", "webhook_secret": "s" * 32},
            "whatsapp": {
                "access_token": "test-token",
                "phone_number_id": "business-123",
                "app_secret": "test-app-secret",
                "verify_token": "v" * 32,
            },
            "ms_teams": {
                "tenant_id": "tenant",
                "client_id": "app",
                "client_secret": "secret",
                "client_state": "c" * 32,
            },
        }
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            for platform, source in self.sources.items():
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)",
                    (source, self.user, platform, '["77","team/channel"]'),
                )
                c.execute(
                    "INSERT INTO source_options VALUES(?,?,?,1)", (source, self.user, '["77"]')
                )
                c.execute(
                    "INSERT INTO source_secrets VALUES(?,?,?)",
                    (source, self.user, encrypt(json.dumps(self.creds[platform]))),
                )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def blocked_request(self, target, original, request, change=None):
        """Hold real synchronous work while independently exercising /health."""
        started = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()

        def blocked(*args, **kwargs):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(3):
                raise AssertionError("The event loop could not release blocked ingress work")
            return original(*args, **kwargs)

        # The safety timer also releases a broken implementation that blocks the
        # event loop, so a regression fails assertions instead of hanging tests.
        timer = threading.Timer(3, release.set)
        timer.start()
        with patch(target, blocked):
            task = asyncio.create_task(request())
            try:
                await asyncio.wait_for(started.wait(), 1)
                health = await asyncio.wait_for(self.client.get("/health"), 0.5)
                self.assertEqual(health.status_code, 200)
                self.assertFalse(task.done(), "Blocked work must still be pending during /health")
                self.assertFalse(release.is_set(), "Ingress stalled until the safety timer fired")
                if change:
                    change()
            finally:
                release.set()
                try:
                    response = await asyncio.wait_for(task, 5)
                finally:
                    timer.cancel()
        return response

    async def telegram(self, payload=None):
        return await self.client.post(
            "/hooks/telegram/" + self.sources["telegram"],
            headers={"x-telegram-bot-api-secret-token": "s" * 32},
            json=payload
            or {
                "update_id": 1,
                "message": {
                    "message_id": 1,
                    "date": int(time.time()),
                    "chat": {"id": 77, "type": "private"},
                    "from": {"id": 77},
                    "text": "A study message",
                },
            },
        )

    async def whatsapp(self):
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": "business-123"},
                                "messages": [
                                    {
                                        "type": "text",
                                        "id": "wa-1",
                                        "from": "77",
                                        "timestamp": str(int(time.time())),
                                        "text": {"body": "A study message"},
                                    }
                                ],
                            }
                        }
                    ]
                }
            ],
        }
        raw = json.dumps(payload).encode()
        signature = hmac.new(b"test-app-secret", raw, hashlib.sha256).hexdigest()
        return await self.client.post(
            "/hooks/whatsapp/" + self.sources["whatsapp"],
            content=raw,
            headers={"x-hub-signature-256": "sha256=" + signature},
        )

    async def teams_bot(self):
        return await self.client.post(
            "/hooks/teams-bot/" + self.sources["ms_teams"],
            json={
                "id": "bot-1",
                "type": "message",
                "conversation": {"id": "77", "conversationType": "personal"},
                "text": "A study message",
                "timestamp": "2030-01-01T00:00:00Z",
                "serviceUrl": "https://smba.trafficmanager.net/emea/",
            },
        )

    async def test_health_responds_while_local_auth_database_is_blocked(self):
        response = await self.blocked_request(
            "app.security.db", security.db, lambda: self.client.get("/api/privacy/erasure")
        )
        self.assertEqual(response.status_code, 200, response.text)

    async def test_health_responds_while_supabase_post_auth_quota_is_blocked(self):
        from app.limits import write_request

        @asynccontextmanager
        async def auth_client():
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"id": self.user}))
            ) as client:
                yield client

        with (
            patch.dict(
                os.environ,
                {
                    "KNOWLY_AUTH_MODE": "supabase",
                    "SUPABASE_URL": "https://auth.test",
                    "SUPABASE_PUBLISHABLE_KEY": "test-key",
                },
            ),
            patch("app.security.http_client", auth_client),
        ):
            response = await self.blocked_request(
                "app.limits.write_request",
                write_request,
                lambda: self.client.get("/api/privacy/erasure"),
            )
        self.assertEqual(response.status_code, 200, response.text)

    async def test_health_responds_while_source_lookup_is_blocked(self):
        response = await self.blocked_request(
            "app.api_hooks._hook_source", api_hooks._hook_source, self.telegram
        )
        self.assertEqual(response.status_code, 200, response.text)

    async def test_health_responds_while_each_provider_ingests(self):
        for platform, request in (
            ("telegram", self.telegram),
            ("whatsapp", self.whatsapp),
            ("ms_teams", self.teams_bot),
        ):
            with (
                self.subTest(platform=platform),
                patch("app.connectors.verify_bot_activity", AsyncMock()),
            ):
                response = await self.blocked_request(
                    "app.api_hooks.ingest_message", api_hooks.ingest_message, request
                )
                self.assertEqual(response.status_code, 200, response.text)

    async def test_health_responds_while_teams_notification_enqueue_is_blocked(self):
        response = await self.blocked_request(
            "app.api_hooks.enqueue",
            api_hooks.enqueue,
            lambda: self.client.post(
                "/hooks/ms_teams/" + self.sources["ms_teams"],
                json={
                    "value": [
                        {
                            "clientState": "c" * 32,
                            "resource": "teams/team/channels/channel/messages/message",
                        }
                    ]
                },
            ),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["job_ids"]), 1)

    async def test_unlink_and_disable_during_blocked_ingest_are_rechecked(self):
        for mutation in ("unlink", "disable"):
            with self.subTest(mutation=mutation):
                with db(write=True) as c:
                    c.execute(
                        "UPDATE sources SET channels='[\"77\"]' WHERE id=?",
                        (self.sources["telegram"],),
                    )
                    c.execute("UPDATE source_options SET enabled=1 WHERE user_id=?", (self.user,))

                def revoke(mutation=mutation):
                    with db(write=True) as c:
                        if mutation == "unlink":
                            c.execute(
                                "UPDATE sources SET channels='[]' WHERE id=?",
                                (self.sources["telegram"],),
                            )
                        else:
                            c.execute(
                                "UPDATE source_options SET enabled=0 WHERE user_id=?", (self.user,)
                            )

                response = await self.blocked_request(
                    "app.api_hooks.ingest_message",
                    api_hooks.ingest_message,
                    self.telegram,
                    change=revoke,
                )
                self.assertEqual(response.json()["results"], [{"status": "discarded"}])
        self.assert_no_ingestion()

    async def test_unlink_and_disable_during_blocked_callback_prevent_enqueue(self):
        from app.telegram_ui import callback_target

        for mutation in ("unlink", "disable"):
            with db(write=True) as c:
                c.execute(
                    "UPDATE sources SET channels='[\"77\"]' WHERE id=?", (self.sources["telegram"],)
                )
                c.execute("UPDATE source_options SET enabled=1 WHERE user_id=?", (self.user,))

            def revoke(mutation=mutation):
                with db(write=True) as c:
                    if mutation == "unlink":
                        c.execute(
                            "UPDATE sources SET channels='[]' WHERE id=?",
                            (self.sources["telegram"],),
                        )
                    else:
                        c.execute(
                            "UPDATE source_options SET enabled=0 WHERE user_id=?", (self.user,)
                        )

            with (
                self.subTest(mutation=mutation),
                patch("app.connectors.request_json", AsyncMock(return_value={"ok": True})),
            ):
                response = await self.blocked_request(
                    "app.telegram_ui.callback_target",
                    callback_target,
                    lambda: self.telegram(
                        {
                            "callback_query": {
                                "id": "callback-1",
                                "from": {"id": 77},
                                "data": "k:cancel_edit",
                                "message": {
                                    "message_id": 2,
                                    "chat": {"id": 77, "type": "private"},
                                },
                            }
                        }
                    ),
                    change=revoke,
                )
                self.assertEqual(response.json()["results"], [{"status": "discarded"}])
        self.assert_no_ingestion()

    def assert_no_ingestion(self):
        with db() as c:
            for table in ("messages", "jobs"):
                self.assertEqual(c.execute("SELECT count(*) AS n FROM " + table).fetchone()["n"], 0)

    async def test_source_credentials_are_fresh_and_fail_closed(self):
        source = self.sources["telegram"]
        for ciphertext in (None, "unreadable-ciphertext"):
            with self.subTest(ciphertext=ciphertext):
                with db(write=True) as c:
                    if ciphertext is None:
                        c.execute("DELETE FROM source_secrets WHERE source_id=?", (source,))
                    else:
                        c.execute(
                            "INSERT INTO source_secrets VALUES(?,?,?)",
                            (source, self.user, ciphertext),
                        )
                response = await self.telegram()
                self.assertEqual(response.status_code, 503, response.text)
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE source_id=?",
                (
                    encrypt(
                        json.dumps({"bot_token": "123:test", "webhook_secret": "rotated-secret"})
                    ),
                    source,
                ),
            )
        self.assertEqual((await self.telegram()).status_code, 401)
        self.assert_no_ingestion()

    async def test_local_auth_rechecks_revoked_token_and_erasure(self):
        self.assertEqual((await self.client.get("/api/privacy/erasure")).status_code, 200)

        with db(write=True) as c:
            c.execute("UPDATE users SET token_hash=? WHERE id=?", ("revoked", self.user))
        self.assertEqual((await self.client.get("/api/privacy/erasure")).status_code, 401)
        with db(write=True) as c:
            c.execute(
                "UPDATE users SET token_hash=? WHERE id=?",
                (hashlib.sha256(self.user.encode()).hexdigest(), self.user),
            )
            c.execute(
                "INSERT INTO account_erasure VALUES(?,?,?,NULL)",
                (self.user, "pending", "2030-01-01T00:00:00Z"),
            )
        self.assertEqual((await self.client.get("/api/sources")).status_code, 403)
        self.assertEqual((await self.client.get("/api/privacy/erasure")).status_code, 200)

    async def test_local_auth_preserves_mutating_request_quota(self):
        with patch.dict(os.environ, {"KNOWLY_WRITES_PER_MINUTE": "1"}):
            first = await self.client.post("/api/sources", json={"platform": "telegram"})
            second = await self.client.post("/api/sources", json={"platform": "telegram"})
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(second.status_code, 429, second.text)
