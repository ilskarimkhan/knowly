"""Local pilot must never fall back to the real server database."""

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.db import db
from tools import windows_pilot


class WindowsPilot(unittest.TestCase):
    def test_additive_business_schema_does_not_recreate_unrelated_tables(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "test.db"
            with patch.dict(
                os.environ, {"KNOWLY_NODE_ROLE": "device", "KNOWLY_DB": str(database)}, clear=True
            ):
                with db(write=True):
                    pass
            with closing(sqlite3.connect(database)) as c:
                c.execute("DROP TABLE telegram_business_bindings")
                c.execute("DROP TABLE learning_reminder_scans")
            windows_pilot.ensure_business_schema(database)
            with closing(sqlite3.connect(database)) as c:
                names = {
                    row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
            self.assertIn("telegram_business_bindings", names)
            self.assertNotIn("learning_reminder_scans", names)
            with self.assertRaises(sqlite3.OperationalError):
                windows_pilot.ensure_business_schema(Path(directory) / "missing.db")

    def test_reuses_empty_database_and_never_uses_inherited_server_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile = root / ".env.windows-pilot"
            database = root / "test.db"
            inherited = {
                "DATABASE_URL": "postgresql://never-connect",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_DB": str(database),
            }
            with (
                patch.dict(os.environ, inherited, clear=True),
                patch.object(windows_pilot, "PROFILE", profile),
                patch.object(windows_pilot, "DB", str(database)),
            ):
                with db(write=True):
                    pass
                with (
                    patch("getpass.getpass", return_value="fake-groq-key"),
                    patch("builtins.input", return_value="да"),
                ):
                    windows_pilot.setup()
                env = windows_pilot.environment()
                self.assertEqual(env["DATABASE_URL"], "")
                self.assertEqual(env["KNOWLY_DB"], str(database))
                with db(read_only=True) as connection:
                    self.assertEqual(
                        connection.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"], 1
                    )
                with self.assertRaises(ValueError):
                    windows_pilot.setup()

    def test_tunnel_rejects_credentials_and_other_hosts(self):
        windows_pilot.validate_tunnel("https://example.trycloudflare.com")
        for url in (
            "http://example.trycloudflare.com",
            "https://evil.com",
            "https://u:p@example.trycloudflare.com",
            "https://example.trycloudflare.com/path",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                windows_pilot.validate_tunnel(url)

    def test_connect_registers_webhook_with_generated_secret(self):
        client = MagicMock()
        responses = [
            {"status": "ok"},
            {"database": "sqlite", "auth": "local"},
            {"ok": True},
            {},
            {},
            {"id": "source-id"},
            {},
            {"command": "/start private"},
            {"ok": True},
            {"ok": True},
        ]
        reply_objects = []
        for value in responses:
            response = MagicMock()
            response.json.return_value = value
            reply_objects.append(response)
        client.request.side_effect = reply_objects
        context = MagicMock()
        context.__enter__.return_value = client
        with (
            patch.object(
                windows_pilot, "environment", return_value={"KNOWLY_PILOT_TOKEN": "private"}
            ),
            patch("builtins.input", return_value="https://test.trycloudflare.com"),
            patch("getpass.getpass", return_value="123456:abcdefgh"),
            patch("httpx.Client", return_value=context),
        ):
            windows_pilot.connect()
        webhook = next(
            call for call in client.request.call_args_list if call.args[1].endswith("/setWebhook")
        )
        self.assertEqual(
            webhook.kwargs["json"]["url"], "https://test.trycloudflare.com/hooks/telegram/source-id"
        )
        self.assertGreaterEqual(len(webhook.kwargs["json"]["secret_token"]), 32)


if __name__ == "__main__":
    unittest.main()
