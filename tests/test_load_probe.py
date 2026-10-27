"""The benchmark must measure the real paths and refuse unsafe database targets."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.load_probe import distribution, postgres_admin


class LoadProbe(unittest.TestCase):
    def test_percentiles_use_nearest_rank_and_keep_empty_metrics_explicit(self):
        self.assertEqual(
            distribution([]), {"count": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}
        )
        self.assertEqual(
            distribution(range(1, 21)), {"count": 20, "p50_ms": 10, "p95_ms": 19, "max_ms": 20}
        )

    def test_postgres_target_cannot_use_cloud_dns_or_host_overrides(self):
        valid = "postgresql://postgres:synthetic@127.0.0.1:5432/knowly_test"
        self.assertEqual(postgres_admin(valid), valid)
        for invalid in (
            "postgresql://postgres@project.supabase.co/postgres",
            "postgresql://postgres@localhost/postgres",
            "postgresql://postgres@127.0.0.1/production",
            valid + "?host=remote.example",
            valid + "#fragment",
            "host=127.0.0.1 dbname=postgres",
            "postgresql://postgres@127.0.0.1:invalid/postgres",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                postgres_admin(invalid)

    def run_probe(self, *arguments):
        return subprocess.run(
            [sys.executable, "-m", "tools.load_probe", *arguments],
            capture_output=True,
            text=True,
            timeout=85,
        )

    def test_real_routes_and_receipts_are_measured_in_a_clean_child(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as folder:
            sentinel = Path(folder) / "configured.db"
            sentinel.write_bytes(b"DO-NOT-OPEN")
            with patch.dict(
                os.environ,
                {
                    "KNOWLY_DB": str(sentinel),
                    "DATABASE_URL": "DO-NOT-CONNECT",
                    "GROQ_API_KEY": "PRIVATE-SENTINEL",
                    "KNOWLY_OFFLINE": "1",
                },
            ):
                result = self.run_probe(
                    "--accounts",
                    "2",
                    "--rounds",
                    "2",
                    "--provider-ms",
                    "10",
                    "--slow-provider-ms",
                    "100",
                    "--compute-ms",
                    "50",
                    "--callback-budget-ms",
                    "60000",
                )
            self.assertEqual(sentinel.read_bytes(), b"DO-NOT-OPEN")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["passed"])
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(report["latency"]["callback"]["count"], 4)
        self.assertEqual(
            report["provider_calls"], {"auth": 4, "ack": 4, "edit": 4, "send": 2, "unexpected": 0}
        )
        self.assertEqual(report["queue"]["final_statuses"], {"completed": 19})
        self.assertEqual(report["queue"]["wait_until_first_dispatch"]["compute"]["count"], 15)
        self.assertEqual(report["queue"]["first_compute_grant_positions_sorted"], [1, 2])
        self.assertNotIn("PRIVATE-SENTINEL", result.stdout + result.stderr)
        self.assertNotIn("DO-NOT-CONNECT", result.stdout + result.stderr)
        self.assertNotIn("Synthetic task", result.stdout)

    def test_budget_failure_has_nonzero_exit_and_still_reports_all_statuses(self):
        result = self.run_probe(
            "--accounts",
            "2",
            "--rounds",
            "1",
            "--provider-ms",
            "10",
            "--slow-provider-ms",
            "0",
            "--compute-ms",
            "0",
            "--callback-budget-ms",
            "1",
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report["passed"])
        self.assertFalse(report["checks"]["callback_p95_within_budget"])
        self.assertTrue(report["checks"]["all_http_successful"])
        self.assertEqual(report["http_and_navigation_statuses"]["navigation"], {"updated": 2})

    def test_postgres_requires_both_explicit_disposable_switches(self):
        result = self.run_probe("--backend", "postgres")
        self.assertEqual(result.returncode, 2)
        self.assertIn("PostgreSQL requires", result.stderr)


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class LoadProbePostgreSQL(unittest.TestCase):
    def test_probe_owns_and_removes_its_database_without_changing_fixture_tables(self):
        from unittest.mock import patch

        import psycopg

        admin = postgres_admin(os.environ["KNOWLY_TEST_POSTGRES"])
        with psycopg.connect(admin) as c:
            before_databases = c.execute(
                "SELECT datname FROM pg_database WHERE datname LIKE 'knowly_load_%'"
            ).fetchall()
            before_tables = c.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
            ).fetchall()
        with patch.dict(os.environ, {"KNOWLY_LOAD_POSTGRES_ADMIN": admin}):
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.load_probe",
                    "--backend",
                    "postgres",
                    "--disposable-postgres",
                    "--accounts",
                    "2",
                    "--rounds",
                    "1",
                    "--provider-ms",
                    "1",
                    "--slow-provider-ms",
                    "20",
                    "--compute-ms",
                    "1",
                    "--callback-budget-ms",
                    "60000",
                ],
                capture_output=True,
                text=True,
                timeout=85,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)["passed"])
        with psycopg.connect(admin) as c:
            self.assertEqual(
                c.execute(
                    "SELECT datname FROM pg_database WHERE datname LIKE 'knowly_load_%'"
                ).fetchall(),
                before_databases,
            )
            self.assertEqual(
                c.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
                ).fetchall(),
                before_tables,
            )
