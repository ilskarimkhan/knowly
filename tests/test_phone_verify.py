import asyncio
import hashlib
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout, suppress
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app.db import db
from app.main import app
from app.watch import tick
from app.worker import run_once
from tools.phone_verify import documents, planner


class PhoneVerification(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/test.db",
                "DATABASE_URL": "",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "local",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_STORAGE": "local",
                "KNOWLY_FILE_ROOT": self.tmp.name + "/files",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "KNOWLY_PARSER_SANDBOX": "limits",
                "KNOWLY_SQLITE_CIPHER": "sqlite",
                "OLLAMA_EMBED_MODEL": "",
                "GEMINI_EMBED_MODEL": "",
            },
            clear=True,
        )
        self.env.start()
        with db() as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer " + self.user},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def test_real_office_parsers_preview_and_originals(self):
        output = io.StringIO()
        with redirect_stdout(output):
            await documents(self.client)
        self.assertIn("Document check: OK", output.getvalue())
        with db() as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM documents").fetchone()["n"], 2)

    async def test_planner_placement_versions_and_real_worker_rebuild(self):
        async def worker():
            while True:
                tick()
                while await run_once():
                    pass
                await asyncio.sleep(0.05)

        process = asyncio.create_task(worker())
        output = io.StringIO()
        try:
            with patch("builtins.input", return_value="да"), redirect_stdout(output):
                await planner(self.client, wait_seconds=4)
            before = (await self.client.get("http://127.0.0.1:8000/api/timetable")).json()
            with (
                patch("builtins.input", side_effect=AssertionError("Unexpected prompt")),
                redirect_stdout(output),
            ):
                await planner(self.client, wait_seconds=4)
            after = (await self.client.get("http://127.0.0.1:8000/api/timetable")).json()
            self.assertEqual(before, after)
        finally:
            process.cancel()
            with suppress(asyncio.CancelledError):
                await process
        self.assertIn("Planner check: OK", output.getvalue())
        with db() as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM plans").fetchone()["n"], 2)
            rows = c.execute("SELECT status,not_before FROM task_details").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(row["status"] == "completed" for row in rows))
            self.assertTrue(all(row["not_before"] for row in rows))

    async def test_declining_new_schedule_does_not_create_data(self):
        with patch("builtins.input", return_value="нет"), redirect_stdout(io.StringIO()):
            await planner(self.client, wait_seconds=0)
        with db() as c:
            for table in ("tasks", "schedules", "plans"):
                self.assertEqual(c.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"], 0)
