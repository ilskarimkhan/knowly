"""Unit tests for deploy/preflight.py configuration and readiness checks."""

import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from cryptography.fernet import Fernet

from deploy.preflight import main


class DeployPreflight(unittest.TestCase):
    def valid_env(self):
        return {
            "KNOWLY_DOMAIN": "knowly.kz",
            "DATABASE_URL": "postgresql://user:pass@db.example.kz:5432/knowly?sslmode=require",
            "SUPABASE_URL": "https://komgscpsbbdceldjuvgh.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-publishable-key",
            "SUPABASE_SECRET_KEY": "test-secret-key",
            "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "KNOWLY_PARSER_URL": "http://parser:8001",
            "KNOWLY_PARSER_TOKEN": "secret-parser-token-12345",
            "GROQ_API_KEY": "groq-key",
            "GROQ_MODEL": "openai/gpt-oss-20b",
        }

    def test_missing_required_env_vars(self):
        with patch.dict(os.environ, {}, clear=True), patch("sys.argv", ["preflight.py"]):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = main()
            self.assertEqual(code, 1)
            err = stderr.getvalue()
            self.assertIn("KNOWLY_DOMAIN is required", err)
            self.assertIn("DATABASE_URL is required", err)
            self.assertIn("SUPABASE_URL is required", err)
            self.assertIn("KNOWLY_ENCRYPTION_KEY is required", err)
            self.assertIn("KNOWLY_PARSER_URL is required", err)
            self.assertIn("KNOWLY_PARSER_TOKEN is required", err)
            self.assertIn("SUPABASE_SECRET_KEY is required", err)
            self.assertIn("SUPABASE_PUBLISHABLE_KEY is required", err)

    def test_invalid_domain_rejected(self):
        invalid_domains = [
            "api.example",
            "test.invalid",
            "my-domain.test",
            "localhost",
            "domain with spaces.kz",
            "http://knowly.kz",
        ]
        base_env = self.valid_env()
        for domain in invalid_domains:
            env = dict(base_env, KNOWLY_DOMAIN=domain)
            with patch.dict(os.environ, env, clear=True), patch("sys.argv", ["preflight.py"]):
                stderr = io.StringIO()
                with redirect_stderr(stderr):
                    code = main()
                self.assertEqual(code, 1, f"Domain {domain} should be rejected")
                self.assertIn("KNOWLY_DOMAIN must be your real DNS hostname", stderr.getvalue())

    def test_database_url_tls_enforced(self):
        base_env = self.valid_env()
        # Missing sslmode
        env = dict(base_env, DATABASE_URL="postgresql://user:pass@db.example.kz:5432/knowly")
        with patch.dict(os.environ, env, clear=True), patch("sys.argv", ["preflight.py"]):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = main()
            self.assertEqual(code, 1)
            self.assertIn("DATABASE_URL must require TLS", stderr.getvalue())

        # Insecure sslmode=disable
        env = dict(
            base_env,
            DATABASE_URL="postgresql://user:pass@db.example.kz:5432/knowly?sslmode=disable",
        )
        with patch.dict(os.environ, env, clear=True), patch("sys.argv", ["preflight.py"]):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = main()
            self.assertEqual(code, 1)
            self.assertIn("DATABASE_URL must require TLS", stderr.getvalue())

        # Invalid scheme
        env = dict(base_env, DATABASE_URL="mysql://user:pass@db.example.kz:5432/knowly")
        with patch.dict(os.environ, env, clear=True), patch("sys.argv", ["preflight.py"]):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = main()
            self.assertEqual(code, 1)
            self.assertIn("DATABASE_URL must be a valid PostgreSQL URI", stderr.getvalue())

    def test_invalid_fernet_key_rejected(self):
        env = dict(self.valid_env(), KNOWLY_ENCRYPTION_KEY="not-a-fernet-key")
        with patch.dict(os.environ, env, clear=True), patch("sys.argv", ["preflight.py"]):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = main()
            self.assertEqual(code, 1)
            self.assertIn(
                "KNOWLY_ENCRYPTION_KEY must be a valid persistent Fernet key", stderr.getvalue()
            )

    def test_invalid_supabase_url_rejected(self):
        base_env = self.valid_env()
        # HTTP instead of HTTPS
        env = dict(base_env, SUPABASE_URL="http://project.supabase.co")
        with patch.dict(os.environ, env, clear=True), patch("sys.argv", ["preflight.py"]):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = main()
            self.assertEqual(code, 1)
            self.assertIn("SUPABASE_URL must be an HTTPS project origin", stderr.getvalue())

        # URL with credentials
        env = dict(base_env, SUPABASE_URL="https://user:pass@project.supabase.co")
        with patch.dict(os.environ, env, clear=True), patch("sys.argv", ["preflight.py"]):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = main()
            self.assertEqual(code, 1)
            self.assertIn("SUPABASE_URL must be an HTTPS project origin", stderr.getvalue())

    def test_valid_configuration_succeeds_without_secret_leak(self):
        env = self.valid_env()
        secret_tokens = [
            env["SUPABASE_SECRET_KEY"],
            env["KNOWLY_ENCRYPTION_KEY"],
            env["KNOWLY_PARSER_TOKEN"],
            env["GROQ_API_KEY"],
        ]
        with patch.dict(os.environ, env, clear=True), patch("sys.argv", ["preflight.py"]):
            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main()
            self.assertEqual(code, 0)
            self.assertEqual(stderr.getvalue(), "")
            out = stdout.getvalue()
            self.assertIn("Configuration fields validated (credential values omitted).", out)
            for secret in secret_tokens:
                self.assertNotIn(secret, out, "Secret credential must not be printed")


if __name__ == "__main__":
    unittest.main()
