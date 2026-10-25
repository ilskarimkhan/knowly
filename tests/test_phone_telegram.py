import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from tools import phone_connect


class PhoneTelegram(unittest.IsolatedAsyncioTestCase):
    async def check_setup(self, foreign=False):
        source_id = "ea1c8ebd-09fe-42e3-a687-4fd41fb85245"
        bot_token = "12345:test_secret"
        sources = []
        writes = []
        webhook = "https://other.example/bot" if foreign else ""
        credentials = {}

        def respond(request):
            nonlocal webhook
            path = request.url.path
            if request.url.host.endswith("trycloudflare.com"):
                self.assertNotIn("authorization", request.headers)
                return httpx.Response(200, json={"status": "ok"})
            if request.url.host == "api.telegram.org":
                self.assertNotIn("authorization", request.headers)
                method = path.rsplit("/", 1)[1]
                if method == "getMe":
                    result = {"id": 12345, "username": "knowly_test_bot"}
                elif method == "getWebhookInfo":
                    result = {"url": webhook}
                else:
                    self.assertEqual(method, "setWebhook")
                    body = json.loads(request.content)
                    self.assertEqual(body["secret_token"], credentials["webhook_secret"])
                    self.assertGreaterEqual(len(body["secret_token"]), 32)
                    self.assertNotIn("drop_pending_updates", body)
                    webhook = body["url"]
                    self.assertEqual(
                        webhook, "https://current.trycloudflare.com/hooks/telegram/" + source_id
                    )
                    result = True
                return httpx.Response(200, json={"ok": True, "result": result})
            self.assertEqual(request.url.host, "127.0.0.1")
            self.assertEqual(request.headers["authorization"], "Bearer user-session")
            if request.method != "GET":
                self.assertFalse(foreign, "Existing unrelated webhook must not be changed")
                writes.append(path)
            if path == "/api/capabilities":
                result = {"auth": "supabase", "database": "postgresql", "mode": "cloud"}
            elif path == "/api/sources" and request.method == "GET":
                result = sources
            elif path == "/api/sources":
                self.assertEqual(json.loads(request.content)["allowed_channels"], [])
                sources.append({"id": source_id, "platform": "telegram"})
                result = {"id": source_id}
            elif path.endswith("/credentials"):
                credentials.update(json.loads(request.content))
                self.assertEqual(credentials["bot_token"], bot_token)
                result = {"status": "stored"}
            elif path.endswith("/link-code"):
                result = {"command": "/start test-link-code"}
            else:
                self.fail("Unexpected request")
            return httpx.Response(200, json=result)

        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder) / "profile"
            profile.write_text("")
            marker = Path(folder) / "telegram.json"
            output = io.StringIO()
            with (
                patch.object(phone_connect, "PROFILE", profile),
                patch.object(phone_connect, "TELEGRAM_LINK", marker),
                patch.object(phone_connect, "login", AsyncMock(return_value="user-session")),
                patch.dict(os.environ, {}),
                redirect_stdout(output),
            ):
                async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                    for _ in range(1 if foreign else 2):
                        with patch(
                            "builtins.input",
                            side_effect=["https://current.trycloudflare.com", bot_token],
                        ):
                            if foreign:
                                with self.assertRaises(SystemExit):
                                    await phone_connect.telegram_check(client)
                            else:
                                await phone_connect.telegram_check(client)
                                # A changed Quick Tunnel must reuse the same owned source.
                                webhook = webhook.replace("current.", "previous.")
            if foreign:
                self.assertEqual(writes, [])
                self.assertFalse(marker.exists())
            else:
                self.assertEqual(writes.count("/api/sources"), 1)
                self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
                self.assertIn("Telegram webhook: OK", output.getvalue())
                self.assertIn("/start test-link-code", output.getvalue())
            self.assertNotIn(bot_token, output.getvalue())
            self.assertNotIn("user-session", output.getvalue())

    async def test_setup_and_reconnect_reuse_owned_source(self):
        await self.check_setup()

    async def test_foreign_webhook_is_preserved(self):
        await self.check_setup(foreign=True)
