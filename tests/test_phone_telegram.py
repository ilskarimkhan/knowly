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
                elif method == "setMyCommands":
                    self.assertIn(
                        "menu", {c["command"] for c in json.loads(request.content)["commands"]}
                    )
                    result = True
                elif method == "setChatMenuButton":
                    menu = json.loads(request.content)["menu_button"]
                    self.assertEqual(menu["type"], "web_app")
                    self.assertEqual(
                        menu["web_app"]["url"],
                        "https://current.trycloudflare.com/mini/" + source_id,
                    )
                    result = True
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
                if os.name != "nt":
                    self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
                self.assertIn("Telegram webhook: OK", output.getvalue())
                self.assertIn("/start test-link-code", output.getvalue())
            self.assertNotIn(bot_token, output.getvalue())
            self.assertNotIn("user-session", output.getvalue())

    async def test_setup_and_reconnect_reuse_owned_source(self):
        await self.check_setup()

    async def test_foreign_webhook_is_preserved(self):
        await self.check_setup(foreign=True)


class PhoneTelegramUIRegistration(unittest.IsolatedAsyncioTestCase):
    async def check_registration(self, features):
        calls = []
        source = "ea1c8ebd-09fe-42e3-a687-4fd41fb85245"

        def respond(request):
            calls.append(request.url.path)
            if request.url.path == "/health":
                self.assertNotIn("authorization", request.headers)
                return httpx.Response(200, json={"status": "ok", "features": features})
            self.assertEqual(request.headers["authorization"], "Bearer user-session")
            if request.url.path == "/api/sources":
                return httpx.Response(
                    200, json=[{"id": source, "platform": "telegram", "enabled": 1}]
                )
            self.assertEqual(request.url.path, f"/api/sources/{source}/register")
            return httpx.Response(200, json={"status": "registered"})

        real_client = httpx.AsyncClient

        def client(**kwargs):
            return real_client(transport=httpx.MockTransport(respond), **kwargs)

        with tempfile.TemporaryDirectory() as folder:
            with (
                patch.object(phone_connect, "TELEGRAM_LINK", Path(folder) / "missing.json"),
                patch.object(phone_connect, "login", AsyncMock(return_value="user-session")),
                patch.dict(
                    os.environ, {"KNOWLY_PUBLIC_BASE_URL": "https://current.trycloudflare.com"}
                ),
                patch("tools.phone_connect.httpx.AsyncClient", side_effect=client),
                redirect_stdout(io.StringIO()),
            ):
                if features:
                    await phone_connect.telegram_ui()
                    self.assertEqual(calls[-1], f"/api/sources/{source}/register")
                else:
                    with self.assertRaises(SystemExit):
                        await phone_connect.telegram_ui()
                    self.assertEqual(calls, ["/health"])

    async def test_registers_ui_for_owned_bot_without_asking_for_bot_token(self):
        await self.check_registration({"telegram_ui": True})

    async def test_old_running_api_is_detected_before_registering(self):
        await self.check_registration({})


class PhoneTelegramLatency(unittest.IsolatedAsyncioTestCase):
    async def check_report(self, current=True, samples=None):
        calls = []

        def respond(request):
            calls.append(request.url.path)
            self.assertEqual(request.method, "GET")
            if request.url.path == "/health":
                self.assertNotIn("authorization", request.headers)
                return httpx.Response(200, json={"features": {"telegram_batched_reads": current}})
            self.assertEqual(request.url.path, "/api/runtime/telegram-latency")
            self.assertEqual(request.headers["authorization"], "Bearer private-session")
            return httpx.Response(200, json={"samples": samples or []})

        real_client = httpx.AsyncClient

        def client(**kwargs):
            return real_client(transport=httpx.MockTransport(respond), **kwargs)

        output = io.StringIO()
        with (
            patch("tools.phone_connect.httpx.AsyncClient", side_effect=client),
            patch.object(
                phone_connect, "login", AsyncMock(return_value="private-session")
            ) as login,
            redirect_stdout(output),
        ):
            if current:
                await phone_connect.telegram_speed()
                self.assertEqual(len(calls), 2)
            else:
                with self.assertRaises(SystemExit):
                    await phone_connect.telegram_speed()
                login.assert_not_called()
        self.assertNotIn("private-session", output.getvalue())
        return output.getvalue()

    async def test_reports_real_samples_without_messages_or_ai(self):
        output = await self.check_report(
            samples=[
                {
                    "view": "tasks",
                    "source_ms": 300,
                    "render_ms": 400,
                    "access_ms": 200,
                    "delivery_ms": 500,
                    "ack_ms": 100,
                    "total_ms": 1400,
                }
            ]
        )
        self.assertIn("всего в API=1400 мс", output)

    async def test_empty_report_explains_how_to_collect_samples(self):
        self.assertIn("Замеров пока нет", await self.check_report())

    async def test_old_api_stops_before_login(self):
        await self.check_report(current=False)
