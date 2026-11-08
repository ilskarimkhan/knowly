import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.models import AgentReply
from tools.phone_pilot import FEATURES, benchmark, fixtures, preflight, run


class PhonePilot(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.requests = []
        self.flags = {name: True for name in FEATURES}
        self.user = str(uuid4())
        self.schedule_missing = False

        def respond(request):
            self.requests.append(request)
            self.assertEqual(request.method, "GET")
            path = request.url.path
            data = {
                "/health": {"features": self.flags},
                "/api/capabilities": {"auth": "supabase", "database": "postgresql"},
                "/api/sources": [
                    {"platform": "telegram", "enabled": True, "agent_channels": ["PRIVATE-CHANNEL"]}
                ],
                "/api/timetable": {"timezone": "Asia/Qyzylorda"},
                "/api/sync/identity": {"user_id": self.user},
            }
            if path == "/api/timetable" and self.schedule_missing:
                return httpx.Response(409, json={"detail": "not configured"})
            return httpx.Response(200, json=data[path])

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(respond), timeout=30)
        self.login = patch("tools.phone_pilot.login", AsyncMock(return_value="PRIVATE-JWT"))
        self.login.start()

    async def asyncTearDown(self):
        await self.client.aclose()
        self.login.stop()
        self.tmp.cleanup()

    async def test_old_api_fails_before_authentication_or_fixture_creation(self):
        self.flags.clear()
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()):
            await preflight(self.client)
        self.assertEqual([r.url.path for r in self.requests], ["/health"])
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_missing_schedule_is_reported_without_creating_it(self):
        self.schedule_missing = True
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()):
            await preflight(self.client)
        self.assertEqual(self.requests[-1].url.path, "/api/timetable")
        self.assertTrue(all(r.method == "GET" for r in self.requests))

    async def test_default_run_only_reads_and_never_calls_ai_or_prints_credentials(self):
        real_client = self.client
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def client(**kwargs):
            yield real_client

        output = io.StringIO()
        with (
            patch("tools.phone_pilot.httpx.AsyncClient", client),
            patch("app.ai.ai.generate", AsyncMock()) as ai,
            redirect_stdout(output),
        ):
            directory = await run(self.root / "pilot")
        ai.assert_not_called()
        self.assertEqual(len(list(directory.glob("*.txt"))), 4)
        self.assertNotIn("PRIVATE-JWT", output.getvalue())
        self.assertNotIn("PRIVATE-CHANNEL", output.getvalue())
        self.assertNotIn(self.user, output.getvalue())
        self.assertIn("ещё не проверены", output.getvalue())

    async def test_generated_text_is_parseable_and_dates_respect_local_day(self):
        from app.documents import parse_async

        directory = fixtures(
            self.root / "fixtures", "Asia/Qyzylorda", datetime(2030, 1, 7, 23, tzinfo=timezone.utc)
        )
        manifest = json.loads((directory / "expected.json").read_text())
        self.assertEqual(manifest["01_assignments.txt"][0]["deadline"], "2030-01-10T18:00:00+05:00")
        self.assertIsNone(manifest["02_missing_fields.txt"]["deadline"])
        with patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "local",
                "KNOWLY_PARSER_SANDBOX": "limits",
            },
            clear=True,
        ):
            parsed = await parse_async("study.txt", (directory / "01_assignments.txt").read_bytes())
        self.assertFalse(parsed["needs_ocr"])
        self.assertIn("Пифагор", parsed["text"])
        self.assertIn("Строение клетки", parsed["text"])

    async def test_benchmark_keeps_completed_case_when_next_request_fails(self):
        directory = self.root / "checkpoint"
        directory.mkdir()
        with (
            patch(
                "app.ai.ai.generate",
                AsyncMock(
                    side_effect=[AgentReply(reply="No tasks"), HTTPException(503, "Unavailable")]
                ),
            ),
            redirect_stdout(io.StringIO()),
            self.assertRaises(HTTPException),
        ):
            await benchmark(self.client, directory)
        predictions = json.loads((directory / "predictions.json").read_text())
        self.assertEqual(list(predictions), ["ru_explicit"])
        if os.name != "nt":
            self.assertEqual((directory / "predictions.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual([r.url.path for r in self.requests], ["/api/sync/identity"])
