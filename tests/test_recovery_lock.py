"""Recovery mode must block API work and worker startup without touching data."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app.main import app
from app.readiness import check
from app.worker import loop


class RecoveryLock(unittest.IsolatedAsyncioTestCase):
    async def test_locked_api_rejects_data_and_hooks_but_keeps_liveness(self):
        with patch.dict(os.environ, {"KNOWLY_RECOVERY_LOCK": "1"}):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                self.assertEqual((await client.get("/health")).status_code, 200)
                for method, path in (
                    ("GET", "/ready"),
                    ("GET", "/api/tasks"),
                    ("POST", "/hooks/telegram/source"),
                ):
                    response = await client.request(method, path)
                    self.assertEqual(response.status_code, 503)
                    self.assertEqual(response.json()["detail"]["code"], "RECOVERY_LOCKED")
                    self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(check()["status"], "not_ready")

    async def test_worker_refuses_both_modes_without_creating_database(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(
                os.environ,
                {
                    "KNOWLY_DB": str(Path(folder) / "db"),
                    "KNOWLY_NODE_ROLE": "device",
                    "KNOWLY_RECOVERY_LOCK": "1",
                },
                clear=True,
            ),
        ):
            for once in (False, True):
                with self.assertRaisesRegex(RuntimeError, "disabled during recovery"):
                    await asyncio.wait_for(loop(once), 2)
            self.assertFalse((Path(folder) / "db").exists())

    async def test_invalid_value_fails_closed(self):
        with patch.dict(os.environ, {"KNOWLY_RECOVERY_LOCK": "typo"}):
            with self.assertRaises(RuntimeError):
                await loop()
