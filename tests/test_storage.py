import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.documents import delete_original, original, store_original


class StorageKeys(unittest.IsolatedAsyncioTestCase):
    async def test_modern_and_legacy_keys_for_all_operations(self):
        client_class = httpx.AsyncClient
        for modern in (True, False):
            key = "sb_secret_test" if modern else "legacy-test-jwt"
            seen = []

            def respond(request, seen=seen, key=key, modern=modern):
                seen.append(request.method)
                self.assertEqual(request.headers["apikey"], key)
                if modern:
                    self.assertNotIn("authorization", request.headers)
                else:
                    self.assertEqual(request.headers["authorization"], "Bearer " + key)
                if request.method == "GET":
                    return httpx.Response(200, content=b"private original")
                return httpx.Response(200, json={})

            def client(**kwargs):
                return client_class(transport=httpx.MockTransport(respond), **kwargs)

            with (
                patch.dict(
                    os.environ,
                    {
                        "KNOWLY_NODE_ROLE": "server",
                        "KNOWLY_MODE": "cloud",
                        "KNOWLY_STORAGE": "supabase",
                        "SUPABASE_URL": "https://test.supabase.co",
                        "SUPABASE_SECRET_KEY": key if modern else "",
                        "SUPABASE_SERVICE_ROLE_KEY": "ignored-legacy" if modern else key,
                    },
                    clear=True,
                ),
                patch("app.documents.httpx.AsyncClient", side_effect=client),
            ):
                user, document = str(uuid4()), str(uuid4())
                await store_original(user, document, "txt", b"private original")
                self.assertEqual(await original(user, document, "txt"), b"private original")
                await delete_original(user, document, "txt")
                self.assertEqual(seen, ["POST", "GET", "DELETE"])

    async def test_missing_credentials_fail_before_network(self):
        with (
            patch.dict(
                os.environ,
                {
                    "KNOWLY_NODE_ROLE": "server",
                    "KNOWLY_MODE": "cloud",
                    "KNOWLY_STORAGE": "supabase",
                    "SUPABASE_URL": "https://test.supabase.co",
                },
                clear=True,
            ),
            patch("app.documents.httpx.AsyncClient") as client,
        ):
            user, document = str(uuid4()), str(uuid4())
            for operation in (
                store_original(user, document, "txt", b"test"),
                original(user, document, "txt"),
                delete_original(user, document, "txt"),
            ):
                with self.assertRaises(HTTPException) as error:
                    await operation
                self.assertEqual(error.exception.status_code, 503)
            client.assert_not_called()
