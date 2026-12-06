"""tests/test_security_hardening.py - Security & Boundary Hardening tests (Task 1)."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from app.db import db
from app.main import app


def _provision_user(user_id: str, raw_token: str) -> dict[str, str]:
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    with db(write=True) as c:
        c.execute(
            "INSERT INTO users (id, token_hash) VALUES (?, ?) "
            "ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash",
            (user_id, digest),
        )
        c.execute(
            "INSERT INTO user_state (user_id, revision) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
    return {"Authorization": f"Bearer {raw_token}"}


class TestSecurityHardening(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = str(Path(self.tmp.name) / "sec_test.db")
        self._env_patch = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.db_path,
                "DATABASE_URL": "",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=False,
        )
        self._env_patch.start()
        self.client = TestClient(app)
        self.u1 = f"sec_u1_{uuid4().hex[:6]}"
        self.u2 = f"sec_u2_{uuid4().hex[:6]}"
        self.h1 = _provision_user(self.u1, f"tok_{self.u1}")
        self.h2 = _provision_user(self.u2, f"tok_{self.u2}")

    def tearDown(self):
        self._env_patch.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 1. Auth & Tenant Isolation on /api/watcher and /api/auth
    # ------------------------------------------------------------------

    def test_watcher_routes_require_owner_auth_and_isolate_tenants(self):
        # Unauthenticated requests must be rejected with 401
        self.assertEqual(
            self.client.post(
                "/api/watcher/targets",
                json={"url": "https://university.edu/schedule"},
            ).status_code,
            401,
        )
        self.assertEqual(self.client.get("/api/watcher/targets").status_code, 401)
        self.assertEqual(self.client.post("/api/watcher/targets/t1/check").status_code, 401)
        self.assertEqual(self.client.delete("/api/watcher/targets/t1").status_code, 401)

        # User 1 creates target
        create_resp = self.client.post(
            "/api/watcher/targets",
            headers=self.h1,
            json={"url": "https://university.edu/schedule", "title": "Schedule"},
        )
        self.assertEqual(create_resp.status_code, 201)
        target_id = create_resp.json()["id"]

        # User 2 must not see, check, or delete User 1's target
        list_u2 = self.client.get("/api/watcher/targets", headers=self.h2)
        self.assertEqual(list_u2.status_code, 200)
        self.assertEqual(list_u2.json()["targets"], [])

        check_u2 = self.client.post(f"/api/watcher/targets/{target_id}/check", headers=self.h2)
        self.assertEqual(check_u2.status_code, 404)

        del_u2 = self.client.delete(f"/api/watcher/targets/{target_id}", headers=self.h2)
        self.assertEqual(del_u2.status_code, 200)
        self.assertFalse(del_u2.json().get("deleted"))

        # Target still exists for User 1
        list_u1 = self.client.get("/api/watcher/targets", headers=self.h1)
        self.assertEqual(len(list_u1.json()["targets"]), 1)

    def test_auth_hub_routes_require_owner_auth_and_isolate_tenants(self):
        self.assertEqual(self.client.get("/api/auth/google/start").status_code, 401)
        self.assertEqual(self.client.get("/api/auth/integrations").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/auth/integrations/disconnect",
                json={"provider": "google"},
            ).status_code,
            401,
        )

        with patch.dict(os.environ, {"KNOWLY_OAUTH_ALLOW_MOCK": "1"}, clear=False):
            start_u1 = self.client.get("/api/auth/google/start", headers=self.h1)
            self.assertEqual(start_u1.status_code, 200)
            state = start_u1.json()["state"]

            cb = self.client.get(f"/api/auth/google/callback?code=mock_code&state={state}")
            self.assertEqual(cb.status_code, 200)

        # User 1 sees connected; User 2 sees disconnected
        list_u1 = self.client.get("/api/auth/integrations", headers=self.h1).json()["integrations"]
        list_u2 = self.client.get("/api/auth/integrations", headers=self.h2).json()["integrations"]
        g1 = next(x for x in list_u1 if x["provider"] == "google")
        g2 = next(x for x in list_u2 if x["provider"] == "google")
        self.assertEqual(g1["status"], "connected")
        self.assertEqual(g2["status"], "disconnected")

        # User 2 disconnect cannot affect User 1
        disc_u2 = self.client.post(
            "/api/auth/integrations/disconnect",
            headers=self.h2,
            json={"provider": "google"},
        )
        self.assertEqual(disc_u2.status_code, 200)
        list_u1_after = self.client.get("/api/auth/integrations", headers=self.h1).json()[
            "integrations"
        ]
        self.assertEqual(
            next(x for x in list_u1_after if x["provider"] == "google")["status"], "connected"
        )

    # ------------------------------------------------------------------
    # 2. Strict SSRF Guard & Enforcement
    # ------------------------------------------------------------------

    def test_ssrf_guard_blocks_private_loopback_and_encoded_ips(self):
        from app.ssrf_guard import validate_public_http_url

        unsafe_urls = [
            "http://127.0.0.1:8000",
            "http://169.254.169.254/latest/meta-data/",
            "http://2130706433",
            "http://0x7f000001",
            "http://0177.0.0.1",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://localhost:8000/admin",
            "http://api.localhost/test",
            "http://printer.local/status",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://service.internal/",
            "http://10.0.0.1/",
            "http://192.168.1.1/",
            "http://172.16.0.1/",
            "http://100.64.0.1/",
            "https://user:pass@example.com/secret",
            "file:///etc/passwd",
            "ftp://example.com/file",
        ]
        for bad in unsafe_urls:
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    validate_public_http_url(bad)

        # DNS resolving to private IP must also be rejected
        with patch(
            "app.ssrf_guard.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))],
        ):
            with self.assertRaises(ValueError):
                validate_public_http_url("https://rebind.example.com/resource")

        # Synthetic offline public domains allowed when DNS fails with gaierror
        with patch("app.ssrf_guard.socket.getaddrinfo", side_effect=socket.gaierror("offline")):
            self.assertEqual(
                validate_public_http_url("https://university.edu/schedule"),
                "https://university.edu/schedule",
            )
            self.assertEqual(
                validate_public_http_url("https://vuz.edu/exams"),
                "https://vuz.edu/exams",
            )

    async def test_smart_reader_blocks_ssrf_and_unsafe_redirects(self):
        from app.smart_reader import fetch_and_read_article

        with self.assertRaises(ValueError):
            await fetch_and_read_article("http://127.0.0.1:8000/secret")

        redirect_resp = MagicMock()
        redirect_resp.status_code = 302
        redirect_resp.headers = {"location": "http://127.0.0.1:8000/internal"}
        with patch("httpx.AsyncClient.get", return_value=redirect_resp):
            with self.assertRaises(ValueError):
                await fetch_and_read_article("https://university.edu/redirect")

    def test_web_watcher_and_playwright_and_image_search_ssrf_enforcement(self):
        from app.playwright_capture import safe_browser_url
        from app.web_image_search import download_verified_image, safe_image_url
        from app.web_watcher import create_watch_target, fetch_page_content

        with db(write=True) as c:
            with self.assertRaises(ValueError):
                create_watch_target(c, self.u1, "http://127.0.0.1:8000")
            with self.assertRaises(ValueError):
                create_watch_target(c, self.u1, "http://169.254.169.254/latest/meta-data/")

        with self.assertRaises(ValueError):
            fetch_page_content("http://2130706433")

        self.assertFalse(safe_browser_url("http://2130706433"))
        self.assertFalse(safe_browser_url("http://[::1]/"))
        self.assertFalse(safe_browser_url("http://metadata.google.internal"))

        # Long Wikimedia URL (> 240 chars) must be accepted by safe_image_url
        long_wiki_url = (
            "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/"
            + ("Long_Educational_Diagram_Title_" * 10)
            + ".png"
        )
        self.assertGreater(len(long_wiki_url), 240)
        self.assertEqual(safe_image_url(long_wiki_url), long_wiki_url)

        # Private/encoded IP still blocked by safe_image_url
        self.assertIsNone(safe_image_url("https://2130706433/evil.png"))
        self.assertIsNone(safe_image_url("https://[::1]/evil.png"))

        # Redirect to private IP blocked in download_verified_image
        _ = (download_verified_image, Image)

    async def test_download_verified_image_blocks_redirect_to_private_ip(self):
        from app.web_image_search import download_verified_image

        mock_resp = MagicMock()
        mock_resp.status_code = 302
        mock_resp.headers = {"location": "http://127.0.0.1:8000/secret.png"}

        class MockCtx:
            async def __aenter__(self):
                return mock_resp

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                return None

        with patch("httpx.AsyncClient.stream", return_value=MockCtx()):
            with self.assertRaises(ValueError) as ctx:
                await download_verified_image("https://upload.wikimedia.org/commons/a.png")
            self.assertIn("redirect", str(ctx.exception).lower())

    async def test_agentic_web_watch_tool_blocks_private_urls(self):
        from app.agentic_engine import WebWatchTargetTool

        tool = WebWatchTargetTool()
        for bad in ("http://127.0.0.1:8000", "http://169.254.169.254", "http://2130706433"):
            res = await tool.execute({"url": bad}, user_id=self.u1)
            self.assertEqual(res.metadata.get("error"), "invalid_url")

    # ------------------------------------------------------------------
    # 3. OAuth Safety Hardening
    # ------------------------------------------------------------------

    def test_auth_hub_xss_escape_and_redirect_uri_allowlist(self):
        from app.auth_hub import render_oauth_success_html, start_oauth_flow

        rendered = render_oauth_success_html(
            provider="<script>alert(1)</script>",
            account_label="<script>alert(2)</script>",
        )
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)

        with db(write=True) as c:
            with self.assertRaises(ValueError):
                start_oauth_flow(c, self.u1, "google", redirect_uri="https://evil.com/steal")
            with self.assertRaises(ValueError):
                start_oauth_flow(
                    c, self.u1, "google", redirect_uri="http://localhost.evil.com/steal"
                )
            with self.assertRaises(ValueError):
                start_oauth_flow(c, self.u1, "google", redirect_uri="javascript:alert(1)")

            ok_local = start_oauth_flow(
                c, self.u1, "google", redirect_uri="http://localhost:3000/callback"
            )
            self.assertIn("auth_url", ok_local)

            with patch.dict(os.environ, {"KNOWLY_PUBLIC_BASE_URL": "https://knowly.app"}):
                ok_pub = start_oauth_flow(
                    c,
                    self.u1,
                    "google",
                    redirect_uri="https://knowly.app/api/auth/google/callback",
                )
                self.assertIn("auth_url", ok_pub)

    def test_auth_hub_atomic_session_consumption_and_mock_gating(self):
        from app.auth_hub import complete_oauth_flow, start_oauth_flow

        # 1. Without KNOWLY_OAUTH_ALLOW_MOCK=1 or test_/mock_ client_id, unconfigured OAuth fails
        env_clean = {
            k: v
            for k, v in os.environ.items()
            if k
            not in (
                "KNOWLY_OAUTH_ALLOW_MOCK",
                "KNOWLY_GOOGLE_CLIENT_ID",
                "KNOWLY_GOOGLE_CLIENT_SECRET",
            )
        }
        with patch.dict(os.environ, env_clean, clear=True):
            with db(write=True) as c:
                s_info = start_oauth_flow(c, self.u1, "google")
                with self.assertRaises(ValueError):
                    complete_oauth_flow(c, "google", "code", s_info["state"])
                acc = c.execute(
                    "SELECT * FROM auth_hub_accounts WHERE user_id=? AND provider='google'",
                    (self.u1,),
                ).fetchone()
                self.assertIsNone(acc)

        # 2. Session must be deleted BEFORE external HTTP call and cannot be replayed
        with patch.dict(
            os.environ,
            {
                "KNOWLY_GOOGLE_CLIENT_ID": "real-client-id",
                "KNOWLY_GOOGLE_CLIENT_SECRET": "real-client-secret",
            },
            clear=False,
        ):
            os.environ.pop("KNOWLY_OAUTH_ALLOW_MOCK", None)
            with db(write=True) as c:
                s_info = start_oauth_flow(c, self.u1, "google")
                state = s_info["state"]
                session_id = s_info["session_id"]

                seen_during_http = {}

                class FakeHttpClient:
                    def post(self, url, data=None, headers=None):
                        row = c.execute(
                            "SELECT * FROM auth_hub_sessions WHERE id=?", (session_id,)
                        ).fetchone()
                        seen_during_http["row"] = row
                        resp = MagicMock()
                        resp.status_code = 200
                        resp.json.return_value = {
                            "access_token": "real_access_tok",
                            "expires_in": 3600,
                        }
                        return resp

                    def get(self, url, headers=None):
                        resp = MagicMock()
                        resp.status_code = 200
                        resp.json.return_value = {"email": "student@university.edu"}
                        return resp

                res = complete_oauth_flow(
                    c, "google", "auth_code", state, http_client=FakeHttpClient()
                )
                self.assertEqual(res["status"], "connected")
                self.assertIsNone(seen_during_http["row"])

                # Replay with same state must fail with 400
                with self.assertRaises(HTTPException) as ctx:
                    complete_oauth_flow(
                        c, "google", "auth_code", state, http_client=FakeHttpClient()
                    )
                self.assertEqual(ctx.exception.status_code, 400)

    # ------------------------------------------------------------------
    # 4. AST Validation & Env Scrubbing for Diagram Sandbox
    # ------------------------------------------------------------------

    def test_diagram_runner_ast_sandbox_and_size_clamp(self):
        from app.diagram_runner import validate_diagram_ast
        from app.infographics import execute_diagram_code

        malicious_payloads = [
            "x = ().__class__.__base__.__subclasses__()",
            "import os\nos.system('echo pwn')",
            "from subprocess import Popen",
            "eval('__import__(\"os\")')",
            "f = open('/etc/passwd')",
            "x = __builtins__['eval']('1')",
            "getattr(plt, '__globals__')",
        ]
        for payload in malicious_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    validate_diagram_ast(payload)
                self.assertIsNone(execute_diagram_code(payload))

        # Valid code passes AST check
        valid = "import matplotlib.pyplot as plt\nfig, ax = plt.subplots(figsize=(6, 4))\nax.plot([1, 2], [3, 4])"
        validate_diagram_ast(valid)

        # Oversized figure is clamped instead of exhausting memory
        huge_fig_code = (
            "import matplotlib.pyplot as plt\n"
            "fig, ax = plt.subplots(figsize=(200, 200), dpi=2000)\n"
            "ax.plot([0, 1], [0, 1])\n"
        )
        png_bytes = execute_diagram_code(huge_fig_code, timeout=15.0)
        self.assertIsNotNone(png_bytes)
        with Image.open(io.BytesIO(png_bytes)) as img:
            self.assertLessEqual(img.width, 16 * 300 + 100)
            self.assertLessEqual(img.height, 12 * 300 + 100)

    def test_execute_diagram_code_scrubs_secrets_from_child_env(self):
        from app.infographics import execute_diagram_code

        captured_env = {}

        def fake_run(*args, **kwargs):
            captured_env.update(kwargs.get("env") or {})
            proc = MagicMock()
            proc.returncode = 0
            proc.stdout = b"\x89PNG\r\n\x1a\nfake"
            proc.stderr = b""
            return proc

        with (
            patch.dict(
                os.environ,
                {
                    "KNOWLY_ENCRYPTION_KEY": "super-secret-fernet-key",
                    "DATABASE_URL": "postgresql://secret",
                    "SUPABASE_SERVICE_ROLE_KEY": "supa-secret",
                    "GROQ_API_KEY": "groq-secret",
                    "GEMINI_API_KEY": "gemini-secret",
                    "CF_API_TOKEN": "cf-secret",
                },
                clear=False,
            ),
            patch("app.infographics.subprocess.run", side_effect=fake_run),
        ):
            execute_diagram_code("import matplotlib.pyplot as plt\nplt.plot([1,2])")

        self.assertEqual(captured_env.get("MPLBACKEND"), "Agg")
        for secret_key in (
            "KNOWLY_ENCRYPTION_KEY",
            "DATABASE_URL",
            "SUPABASE_SERVICE_ROLE_KEY",
            "GROQ_API_KEY",
            "GEMINI_API_KEY",
            "CF_API_TOKEN",
        ):
            self.assertNotIn(secret_key, captured_env)

    # ------------------------------------------------------------------
    # 5. Connector Input Sanitization
    # ------------------------------------------------------------------

    def test_google_connector_strips_crlf_in_gmail_draft(self):
        from app.auth_hub import complete_oauth_flow, start_oauth_flow
        from app.google_connector import create_gmail_draft

        with db(write=True) as c:
            s_info = start_oauth_flow(c, self.u1, "google")
            complete_oauth_flow(
                c, "google", "code", s_info["state"], mock_token_data={"access_token": "tok_g"}
            )

            captured_raw = {}

            class FakeHttp:
                def post(self, url, json=None, headers=None):
                    raw_b64 = json["message"]["raw"]
                    captured_raw["mime"] = base64.urlsafe_b64decode(raw_b64).decode("utf-8")
                    resp = MagicMock()
                    resp.status_code = 200
                    resp.json.return_value = {"id": "draft_1"}
                    return resp

            res = create_gmail_draft(
                c,
                self.u1,
                to_email="prof@uni.edu\r\nBcc: evil@attacker.com",
                subject="Вопрос\r\nCc: leak@attacker.com",
                body_markdown="Здравствуйте",
                http_client=FakeHttp(),
            )
            self.assertNotIn("\r", res["to"])
            self.assertNotIn("\n", res["to"])
            self.assertNotIn("\r", res["subject"])
            self.assertNotIn("\n", res["subject"])
            self.assertNotIn("\r\nBcc:", captured_raw["mime"])
            self.assertNotIn("\r\nCc:", captured_raw["mime"])

    def test_notion_github_connector_rejects_path_traversal(self):
        from app.auth_hub import complete_oauth_flow, start_oauth_flow
        from app.notion_github_connector import get_github_file

        with db(write=True) as c:
            s_info = start_oauth_flow(c, self.u1, "github")
            complete_oauth_flow(
                c, "github", "code", s_info["state"], mock_token_data={"access_token": "tok_gh"}
            )

            for bad_repo in ("invalid_repo", "owner/repo/extra", "../evil", "owner/repo?x=1"):
                with self.assertRaises(ValueError):
                    get_github_file(c, self.u1, bad_repo, "README.md")

            for bad_path in (
                "../../etc/passwd",
                "src/../secret.py",
                "/etc/passwd",
                "file.py?raw=1",
                "file.py#frag",
            ):
                with self.assertRaises(ValueError):
                    get_github_file(c, self.u1, "student/physics-simulations", bad_path)

    # ------------------------------------------------------------------
    # 6. Fix Round 1: Playwright Route Guard & Async Non-Blocking DNS
    # ------------------------------------------------------------------

    async def test_playwright_capture_route_interceptor_and_nav_failure_guard(self):
        from app.playwright_capture import capture_page_or_element

        def _make_cm(mock_page):
            mock_p = AsyncMock()
            mock_browser = AsyncMock()
            mock_context = AsyncMock()
            mock_browser.new_context.return_value = mock_context
            mock_context.new_page.return_value = mock_page
            mock_p.chromium.launch.return_value = mock_browser

            class MockCM:
                async def __aenter__(self):
                    return mock_p

                async def __aexit__(self, exc_type, exc_val, exc_tb):
                    return None

            return MockCM()

        # 1. Verify route interceptor registered before goto aborts private/metadata URLs
        page_ok = AsyncMock()
        page_ok.url = "https://university.edu/sim"
        page_ok.goto.return_value = None
        page_ok.screenshot.return_value = b"\x89PNG\r\n\x1a\nok"

        with patch("app.playwright_capture.async_playwright", return_value=_make_cm(page_ok)):
            shot = await capture_page_or_element("https://university.edu/sim")
            self.assertEqual(shot, b"\x89PNG\r\n\x1a\nok")

        page_ok.route.assert_awaited_once()
        pattern, handler = page_ok.route.call_args.args
        self.assertEqual(pattern, "**/*")

        for unsafe in (
            "http://169.254.169.254/latest/meta-data/",
            "http://127.0.0.1:8000/internal",
        ):
            route = AsyncMock()
            route.request.url = unsafe
            await handler(route)
            route.abort.assert_awaited_once()
            route.continue_.assert_not_awaited()

        safe_route = AsyncMock()
        safe_route.request.url = "https://university.edu/assets/chart.png"
        await handler(safe_route)
        safe_route.continue_.assert_awaited_once()
        safe_route.abort.assert_not_awaited()

        # 2. Navigation failure must return None (never screenshot broken/aborted page)
        page_err = AsyncMock()
        page_err.goto.side_effect = RuntimeError("net::ERR_ABORTED")
        with patch("app.playwright_capture.async_playwright", return_value=_make_cm(page_err)):
            res_err = await capture_page_or_element("https://university.edu/redirect")
            self.assertIsNone(res_err)
            page_err.screenshot.assert_not_awaited()

        # 3. Post-navigation unsafe URL must return None without taking screenshot
        page_bad_url = AsyncMock()
        page_bad_url.goto.return_value = None
        page_bad_url.url = "http://127.0.0.1:8000/admin"
        with patch("app.playwright_capture.async_playwright", return_value=_make_cm(page_bad_url)):
            res_bad = await capture_page_or_element("https://university.edu/redirect")
            self.assertIsNone(res_bad)
            page_bad_url.screenshot.assert_not_awaited()

    async def test_async_ssrf_guard_offloads_dns_off_event_loop(self):
        from app.agentic_engine import WebWatchTargetTool
        from app.playwright_capture import capture_page_or_element
        from app.smart_reader import fetch_and_read_article
        from app.ssrf_guard import async_validate_public_http_url
        from app.web_image_search import download_verified_image

        seen_threads: list[tuple[str, bool]] = []
        main_thread = threading.main_thread()

        def fake_getaddrinfo(host, port, *args, **kwargs):
            seen_threads.append((host, threading.current_thread() is not main_thread))
            if host == "rebind.example.com":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

        # Prepare valid PNG bytes for download_verified_image mock
        img = Image.new("RGB", (320, 240), color="#1E293B")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png_bytes = buf.getvalue()

        mock_stream_resp = AsyncMock()
        mock_stream_resp.status_code = 200
        mock_stream_resp.headers = {"Content-Type": "image/png"}

        async def _aiter_bytes(chunk_size=8192):
            yield png_bytes

        mock_stream_resp.aiter_bytes = _aiter_bytes

        class MockStreamCtx:
            async def __aenter__(self):
                return mock_stream_resp

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                return None

        mock_get_resp = MagicMock()
        mock_get_resp.status_code = 200
        mock_get_resp.url = "https://university.edu/article"
        mock_get_resp.text = (
            "<html><body><h1>Physics</h1>"
            "<p>Long educational paragraph for test.</p>"
            '<img src="https://upload.wikimedia.org/test.png" width="800" height="600" />'
            "</body></html>"
        )

        mock_wiki_resp = MagicMock()
        mock_wiki_resp.status_code = 200
        mock_wiki_resp.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "File:Wave.png",
                        "imageinfo": [{"url": "https://upload.wikimedia.org/wave.png"}],
                    }
                }
            }
        }

        with patch("app.ssrf_guard.socket.getaddrinfo", side_effect=fake_getaddrinfo):
            # 1. Direct async_validate_public_http_url
            norm = await async_validate_public_http_url("https://university.edu/direct")
            self.assertEqual(norm, "https://university.edu/direct")
            with self.assertRaises(ValueError):
                await async_validate_public_http_url("https://rebind.example.com/bad")

            # 2. smart_reader.fetch_and_read_article (including embedded <img> extraction)
            with patch("httpx.AsyncClient.get", return_value=mock_get_resp):
                art = await fetch_and_read_article("https://university.edu/article")
                self.assertIn("Physics", art["title"])
                self.assertEqual(len(art["images"]), 1)

            # 3. web_image_search.download_verified_image
            with patch("httpx.AsyncClient.stream", return_value=MockStreamCtx()):
                raw, _, _ = await download_verified_image("https://upload.wikimedia.org/a.png")
                self.assertEqual(raw, png_bytes)

            # 4. agentic_engine.WebWatchTargetTool
            tool_res = await WebWatchTargetTool().execute(
                {"url": "https://university.edu/watch"}, user_id=self.u1
            )
            self.assertTrue(tool_res.metadata.get("staged"))

            # 5. playwright_capture.capture_page_or_element
            with patch("app.playwright_capture.async_playwright", None):
                await capture_page_or_element("https://university.edu/sim")

            # 6. research_engine.fetch_wikimedia_diagrams
            from app.research_engine import fetch_wikimedia_diagrams

            with (
                patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}),
                patch(
                    "app.media_orchestrator.search_verified_images",
                    AsyncMock(return_value=[]),
                ),
                patch("httpx.AsyncClient.get", return_value=mock_wiki_resp),
            ):
                diags = await fetch_wikimedia_diagrams("wave optics")
                self.assertEqual(len(diags), 1)

        self.assertGreaterEqual(len(seen_threads), 7)
        self.assertTrue(
            all(off_main for _, off_main in seen_threads),
            f"DNS ran on main event-loop thread: {seen_threads}",
        )


if __name__ == "__main__":
    unittest.main()
