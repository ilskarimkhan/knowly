"""Bot Connector key rotation without attacker-driven refresh storms."""

import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from app.connectors import _BOT_KEYS, verify_bot_activity


class TeamsKeys(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.new_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        self.previous = _BOT_KEYS.copy()
        _BOT_KEYS.update(keys=[], expires=0)
        self.activity = {
            "channelId": "msteams",
            "serviceUrl": "https://smba.trafficmanager.net/emea/",
            "channelData": {"tenant": {"id": "tenant"}},
        }
        self.credentials = {"client_id": "app", "tenant_id": "tenant"}

    def tearDown(self):
        _BOT_KEYS.clear()
        _BOT_KEYS.update(self.previous)

    def public(self, private, kid):
        key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
        key.update(kid=kid, endorsements=["msteams"])
        return key

    def token(self, private, kid):
        return "Bearer " + jwt.encode(
            {
                "iss": "https://api.botframework.com",
                "aud": "app",
                "exp": int(time.time() + 300),
                "nbf": int(time.time() - 1),
                "serviceurl": self.activity["serviceUrl"],
            },
            private,
            algorithm="RS256",
            headers={"kid": kid},
        )

    async def test_unique_unknown_kids_share_refresh_and_are_rejected(self):
        key = self.public(self.old_key, "known")
        _BOT_KEYS.update(keys=[key], expires=time.time() + 300)
        metadata = {"jwks_uri": "https://login.botframework.com/v1/.well-known/keys"}

        async def fetch(method, url):
            await asyncio.sleep(0.01)
            return metadata if url.endswith("openidconfiguration") else {"keys": [key]}

        remote = AsyncMock(side_effect=fetch)
        with patch("app.connectors.request_json", remote):
            results = await asyncio.gather(
                *(
                    verify_bot_activity(
                        self.token(self.old_key, f"unknown-{i}"), self.activity, self.credentials
                    )
                    for i in range(25)
                ),
                return_exceptions=True,
            )
            self.assertTrue(
                all(isinstance(x, HTTPException) and x.status_code == 401 for x in results)
            )
            await verify_bot_activity(
                self.token(self.old_key, "known"), self.activity, self.credentials
            )
            with self.assertRaises(HTTPException) as error:
                await verify_bot_activity(
                    self.token(self.old_key, "another"), self.activity, self.credentials
                )
            self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(remote.await_count, 2)

    async def test_rotation_loads_new_key_and_still_checks_signature(self):
        _BOT_KEYS.update(keys=[self.public(self.old_key, "old")], expires=time.time() + 300)
        metadata = {"jwks_uri": "https://login.botframework.com/v1/.well-known/keys"}
        remote = AsyncMock(side_effect=[metadata, {"keys": [self.public(self.new_key, "new")]}])
        with patch("app.connectors.request_json", remote):
            await verify_bot_activity(
                self.token(self.new_key, "new"), self.activity, self.credentials
            )
            with self.assertRaises(HTTPException) as error:
                await verify_bot_activity(
                    self.token(self.old_key, "new"), self.activity, self.credentials
                )
            self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(remote.await_count, 2)

    async def test_outage_is_rate_limited_and_never_accepts_expired_key(self):
        _BOT_KEYS.update(keys=[self.public(self.old_key, "old")], expires=time.time() - 1)
        remote = AsyncMock(side_effect=HTTPException(502, "offline"))
        with patch("app.connectors.request_json", remote):
            with self.assertRaises(HTTPException) as first:
                await verify_bot_activity(
                    self.token(self.old_key, "old"), self.activity, self.credentials
                )
            self.assertEqual(first.exception.status_code, 502)
            with self.assertRaises(HTTPException) as second:
                await verify_bot_activity(
                    self.token(self.old_key, "old"), self.activity, self.credentials
                )
            self.assertEqual(second.exception.status_code, 503)
        self.assertEqual(remote.await_count, 1)

    async def test_cancelled_caller_does_not_cancel_shared_key_refresh(self):
        started, release = asyncio.Event(), asyncio.Event()
        key = self.public(self.new_key, "new")

        async def fetch(method, url):
            if url.endswith("openidconfiguration"):
                started.set()
                await release.wait()
                return {"jwks_uri": "https://login.botframework.com/v1/.well-known/keys"}
            return {"keys": [key]}

        remote = AsyncMock(side_effect=fetch)
        with patch("app.connectors.request_json", remote):
            first = asyncio.create_task(
                verify_bot_activity(
                    self.token(self.new_key, "new"), self.activity, self.credentials
                )
            )
            await asyncio.wait_for(started.wait(), 1)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            second = asyncio.create_task(
                verify_bot_activity(
                    self.token(self.new_key, "new"), self.activity, self.credentials
                )
            )
            release.set()
            await asyncio.wait_for(second, 1)
        self.assertEqual(remote.await_count, 2)

    async def test_untrusted_key_identifier_does_not_trigger_network(self):
        remote = AsyncMock()
        with patch("app.connectors.request_json", remote):
            with self.assertRaises(HTTPException) as error:
                await verify_bot_activity(
                    self.token(self.old_key, "x" * 257), self.activity, self.credentials
                )
        self.assertEqual(error.exception.status_code, 401)
        remote.assert_not_awaited()
