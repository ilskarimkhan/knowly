import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx

from tools import phone_connect


class PhoneChat(unittest.IsolatedAsyncioTestCase):
    async def check_flow(self, allow):
        calls = []

        def respond(request):
            calls.append((request.method, request.url.path))
            path = request.url.path
            if path == "/auth/v1/token":
                self.assertEqual(request.url.params["grant_type"], "refresh_token")
                self.assertEqual(json.loads(request.content), {"refresh_token": "old-refresh"})
                return httpx.Response(
                    200,
                    json={
                        "access_token": "new-access",
                        "refresh_token": "new-refresh",
                        "expires_in": 3600,
                    },
                )
            if path == "/health":
                return httpx.Response(200, json={"status": "ok"})
            self.assertEqual(request.headers["authorization"], "Bearer new-access")
            if path == "/api/capabilities":
                return httpx.Response(
                    200,
                    json={
                        "auth": "supabase",
                        "database": "postgresql",
                        "mode": "cloud",
                        "ai": {"groq": True},
                    },
                )
            self.assertTrue(allow, "Refused permission must prevent all writes and inference")
            body = json.loads(request.content)
            if path == "/api/runtime/preferences":
                self.assertEqual(body, {"mode": "cloud", "age_group": "adult", "country": "KZ"})
            elif path == "/api/runtime/cloud-consent":
                self.assertEqual(body["purposes"], ["chat"])
                self.assertEqual(body["expires_in_seconds"], 3600)
                self.assertTrue(body["acknowledged_external_processing"])
            elif path == "/api/agent/chat":
                self.assertEqual(body["provider"], "groq")
                return httpx.Response(200, json={"reply": "Привет!"})
            else:
                self.fail("Unexpected endpoint")
            return httpx.Response(200, json={})

        with tempfile.TemporaryDirectory() as folder:
            session = Path(folder) / "session.json"
            session.write_text(json.dumps({"refresh_token": "old-refresh", "expires_at": 0}))
            output = io.StringIO()
            with (
                patch.object(phone_connect, "SESSION", session),
                patch.dict(
                    os.environ,
                    {
                        "SUPABASE_URL": "https://example.supabase.co",
                        "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_test",
                    },
                ),
                patch("builtins.input", side_effect=["да", "KZ", "да" if allow else "нет"]),
                redirect_stdout(output),
            ):
                async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                    await phone_connect.chat_check(client)
            if os.name != "nt":
                self.assertEqual(session.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(session.read_text())["refresh_token"], "new-refresh")
            self.assertNotIn("new-access", output.getvalue())
            self.assertNotIn("new-refresh", output.getvalue())
            if allow:
                self.assertIn("Agent chat: OK", output.getvalue())
                self.assertEqual(
                    calls[-3:],
                    [
                        ("PUT", "/api/runtime/preferences"),
                        ("POST", "/api/runtime/cloud-consent"),
                        ("POST", "/api/agent/chat"),
                    ],
                )
            else:
                self.assertEqual(len(calls), 3)

    async def test_refresh_permission_and_chat(self):
        await self.check_flow(True)

    async def test_refusal_never_grants_or_sends_context(self):
        await self.check_flow(False)
