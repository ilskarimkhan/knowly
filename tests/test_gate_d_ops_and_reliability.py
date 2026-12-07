"""Gate D operational readiness, bounded concurrency/queues, alerts, and backup/restore drill tests.

Runs strictly offline under KNOWLY_OFFLINE=1 without external network calls.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from psycopg_pool import PoolTimeout

from app import blocking, connectors, db_metrics
from app.connectors import _BOT_KEYS, verify_bot_activity
from app.db import db
from app.db_errors import unavailable
from app.db_pool import pool_size, pool_snapshot
from app.main import app
from app.ops_alerts import (
    clear_alert_hooks,
    evaluate_alerts,
    record_provider_outcome,
    register_alert_hook,
    reset_provider_health,
)
from app.queueing import QueueFullError, queue_depth_snapshot
from app.service import enqueue
from app.worker_health import HEARTBEAT_TTL, Monitor, activity, clock, publish
from tools.backup_restore_drill import (
    CRITICAL_TABLES,
    restore_and_verify,
    run_backup_restore_drill,
    verify_backup_integrity,
)


def _fresh_monitor() -> Monitor:
    mon = Monitor(1, 1)
    for name in mon.lanes:
        with mon.lane(name):
            activity("idle" if name != "watch" else "poll")
    return mon


class TestGateDOpsAndReliability(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = os.path.join(self.tmp.name, "gate_d.db")
        self.user = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.db_path,
                "KNOWLY_FILE_ROOT": os.path.join(self.tmp.name, "files"),
                "KNOWLY_STORAGE": "local",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "hybrid",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_OFFLINE": "1",
                "KNOWLY_REQUIRE_WORKER": "1",
            },
            clear=False,
        )
        self.env.start()
        reset_provider_health()
        clear_alert_hooks()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(b"gate-d-token").hexdigest()),
            )

    def tearDown(self):
        clear_alert_hooks()
        reset_provider_health()
        self.env.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    async def test_f10_db_pool_bounds_timeouts_and_concurrent_event_loop_safety(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KNOWLY_DB_POOL_SIZE", None)
            self.assertEqual(pool_size(), 3)
        with patch.dict(os.environ, {"KNOWLY_DB_POOL_SIZE": "6"}):
            self.assertEqual(pool_size(), 6)
        for invalid in ("0", "9", "nan", "abc"):
            with (
                self.subTest(val=invalid),
                patch.dict(os.environ, {"KNOWLY_DB_POOL_SIZE": invalid}),
            ):
                with self.assertRaises(RuntimeError):
                    pool_size()

        snap = pool_snapshot()
        self.assertEqual(snap["configured_max_size"], 3)
        self.assertGreater(snap["pool_timeout_seconds"], 0)
        self.assertGreater(snap["statement_timeout_ms"], snap["lock_timeout_ms"])

        with patch.dict(db_metrics._errors, {k: 0 for k in db_metrics.ERRORS}, clear=True):
            err = unavailable(PoolTimeout("pool exhausted"))
            self.assertIsNotNone(err)
            self.assertEqual(err.status_code, 503)
            self.assertEqual(err.detail["code"], "DB_POOL_TIMEOUT")
            self.assertEqual(err.headers.get("Retry-After"), "1")
            self.assertEqual(
                db_metrics.snapshot()["timeout_errors_since_process_start"]["DB_POOL_TIMEOUT"],
                1,
            )

        # Bounded blocking offload protects the asyncio event loop under saturation
        loop = asyncio.get_running_loop()
        if hasattr(loop, "_knowly_blocking_state"):
            delattr(loop, "_knowly_blocking_state")
        gate = threading.Event()
        entered = threading.Event()

        def _slow_io():
            entered.set()
            gate.wait(2.0)
            return "ok"

        try:
            with patch.dict(
                os.environ,
                {
                    "KNOWLY_BLOCKING_CONCURRENCY": "2",
                    "KNOWLY_BLOCKING_MAX_WAITERS": "1",
                    "KNOWLY_BLOCKING_WAIT_SECONDS": "0.05",
                },
            ):
                if hasattr(loop, "_knowly_blocking_state"):
                    delattr(loop, "_knowly_blocking_state")
                tasks = [asyncio.create_task(blocking.run(_slow_io)) for _ in range(6)]
                await asyncio.to_thread(entered.wait, 1.0)
                # Event loop stays responsive while workers are saturated
                t0 = time.monotonic()
                await asyncio.sleep(0.01)
                self.assertLess(time.monotonic() - t0, 0.25)

                results = await asyncio.gather(*tasks, return_exceptions=True)
                rejected = [
                    r
                    for r in results
                    if isinstance(r, HTTPException)
                    and r.status_code == 503
                    and r.detail == {"code": "BLOCKING_CAPACITY_EXCEEDED"}
                ]
                self.assertGreaterEqual(len(rejected), 3)
                gate.set()
        finally:
            gate.set()
            if hasattr(loop, "_knowly_blocking_state"):
                delattr(loop, "_knowly_blocking_state")

    async def test_f11_bounded_queues_backpressure_fast_vs_compute_and_single_flight_jwks(self):
        with patch.dict(
            os.environ,
            {
                "KNOWLY_MAX_PENDING_JOBS": "2",
                "KNOWLY_MAX_GLOBAL_PENDING_JOBS": "2",
            },
        ):
            with db(write=True) as c:
                j1 = enqueue(c, self.user, "study", {"n": 1}, "work-1")
                j2 = enqueue(c, self.user, "extract", {"n": 2}, "work-2")
                self.assertNotEqual(j1, j2)

                with self.assertRaises(QueueFullError) as qerr:
                    enqueue(c, self.user, "study", {"n": 3}, "work-3")
                self.assertEqual(qerr.exception.status_code, 429)
                self.assertEqual(qerr.exception.detail["code"], "QUEUE_FULL")
                self.assertEqual(qerr.exception.headers.get("Retry-After"), "5")

                # `fast` lane (`delivery` + `control`) must remain unblocked when `compute` is full
                r_id = enqueue(c, self.user, "reply", {"text": "ping"}, "fast-reply-1")
                u_id = enqueue(c, self.user, "telegram_ui", {"action": "menu"}, "fast-ui-1")
                self.assertTrue(r_id and u_id)

                q_snap = queue_depth_snapshot(c)
                self.assertEqual(q_snap["lanes"]["compute"]["active"], 2)
                self.assertEqual(q_snap["lanes"]["compute"]["utilization"], 1.0)
                self.assertEqual(q_snap["lanes"]["fast"]["active"], 2)
                self.assertEqual(q_snap["total_active"], 4)

        # Single-flight JWKS refresh: 20 concurrent webhooks with expired cache perform 1 JWKS fetch
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pub_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
        pub_jwk.update(kid="sf-kid-1", endorsements=["msteams"])
        activity_payload = {
            "channelId": "msteams",
            "serviceUrl": "https://smba.trafficmanager.net/emea/",
            "channelData": {"tenant": {"id": "tenant"}},
        }
        creds = {"client_id": "app-id", "tenant_id": "tenant"}
        token = "Bearer " + jwt.encode(
            {
                "iss": "https://api.botframework.com",
                "aud": "app-id",
                "exp": int(time.time() + 300),
                "nbf": int(time.time() - 1),
                "serviceurl": activity_payload["serviceUrl"],
            },
            priv,
            algorithm="RS256",
            headers={"kid": "sf-kid-1"},
        )

        prev_keys = _BOT_KEYS.copy()
        _BOT_KEYS.update(keys=[], expires=0)
        loop = asyncio.get_running_loop()
        if hasattr(loop, "_knowly_teams_keys"):
            delattr(loop, "_knowly_teams_keys")

        async def _mock_fetch(method, url):
            await asyncio.sleep(0.01)
            if url.endswith("openidconfiguration"):
                return {"jwks_uri": "https://login.botframework.com/v1/.well-known/keys"}
            return {"keys": [pub_jwk]}

        remote = AsyncMock(side_effect=_mock_fetch)
        try:
            with patch.object(connectors, "request_json", remote):
                claims_list = await asyncio.gather(
                    *(verify_bot_activity(token, activity_payload, creds) for _ in range(20))
                )
            self.assertEqual(len(claims_list), 20)
            self.assertEqual(remote.await_count, 2)
        finally:
            _BOT_KEYS.clear()
            _BOT_KEYS.update(prev_keys)

    async def test_f13_ready_diagnostics_degradation_alerts_and_backup_restore_drill(self):
        emitted: list[dict] = []
        register_alert_hook(lambda alert: emitted.append(alert))

        mon = _fresh_monitor()
        publish(mon)

        with patch.dict(db_metrics._errors, {k: 0 for k in db_metrics.ERRORS}, clear=True):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                r_ok = await client.get("/ready")
                self.assertEqual(r_ok.status_code, 200, r_ok.text)
                body_ok = r_ok.json()
                self.assertEqual(body_ok["status"], "ready")
                self.assertEqual(body_ok["database"], "ready")
                self.assertEqual(body_ok["worker"], "ready")
                self.assertIn("pool", body_ok)
                self.assertIn("queues", body_ok)
                self.assertEqual(body_ok["worker_heartbeat"]["ready_instances"], 1)
                self.assertEqual(body_ok["alerts"], [])
                serialized = json.dumps(body_ok)
                self.assertNotIn(self.user, serialized)
                self.assertNotIn(mon.instance, serialized)

                # Simulate stale worker heartbeat -> /ready returns 503 + degradation alert
                with db(write=True) as c:
                    c.execute(
                        f"UPDATE worker_heartbeats SET seen_at={clock(c)} - {HEARTBEAT_TTL + 5}"
                    )
                asyncio.get_running_loop()._knowly_readiness = None
                r_stale = await client.get("/ready")
                self.assertEqual(r_stale.status_code, 503, r_stale.text)
                body_stale = r_stale.json()
                self.assertEqual(body_stale["status"], "not_ready")
                codes = {a["code"] for a in body_stale["alerts"]}
                self.assertIn("WORKER_UNAVAILABLE", codes)
                self.assertIn("WORKER_STALE", codes)
                self.assertTrue(any(a["code"] == "WORKER_UNAVAILABLE" for a in emitted))

            # Provider error streak alerts and recovery reset
            for _ in range(5):
                record_provider_outcome("groq", False, error_code="503")
            prov_alerts = evaluate_alerts(emit=False)
            self.assertTrue(
                any(
                    a["code"] == "PROVIDER_ERROR_STREAK" and a["severity"] == "critical"
                    for a in prov_alerts
                )
            )
            record_provider_outcome("groq", True)
            self.assertFalse(
                any(a["code"] == "PROVIDER_ERROR_STREAK" for a in evaluate_alerts(emit=False))
            )

        # Reproducible backup / restore drill + tamper detection
        drill_dir = Path(self.tmp.name) / "drill"
        report = run_backup_restore_drill(work_dir=drill_dir)
        self.assertTrue(report["ok"])
        self.assertEqual(report["integrity_check"], "ok")
        self.assertTrue(report["erasure_schema_ok"])
        self.assertTrue(report["provenance_verified"])
        for tbl in CRITICAL_TABLES:
            self.assertIn(tbl, report["tables_verified"])
            self.assertGreaterEqual(report["tables_verified"][tbl]["count"], 1)

        backup_file = drill_dir / "backup.db"
        manifest_file = drill_dir / "manifest.json"
        self.assertTrue(verify_backup_integrity(backup_file, manifest_file))
        raw_bytes = bytearray(backup_file.read_bytes())
        raw_bytes[-1] ^= 0xFF
        backup_file.write_bytes(bytes(raw_bytes))
        self.assertFalse(verify_backup_integrity(backup_file, manifest_file))
        with self.assertRaises(ValueError):
            restore_and_verify(backup_file, manifest_file, drill_dir / "tampered_restore.db")


if __name__ == "__main__":
    unittest.main()
