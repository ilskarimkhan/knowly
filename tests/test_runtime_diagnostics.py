"""Operational diagnostics never expose another account or job payload."""

import time
import unittest

from app.db import db
from tests.test_route_liveness import RouteLiveness


class RuntimeDiagnostics(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = RouteLiveness.asyncSetUp
    asyncTearDown = RouteLiveness.asyncTearDown

    async def test_owner_scoped_counts_without_payload_or_errors(self):
        now = time.time()
        with db(write=True) as c:
            for ident, user, status, available, lease in (
                ("own-ready", self.user, "pending", now - 20, None),
                ("own-delayed", self.user, "pending", now + 500, None),
                ("own-expired", self.user, "running", now - 40, now - 1),
                ("own-unknown", self.user, "delivery_unknown", now - 5, None),
                ("other-account", "other", "pending", now - 900, None),
            ):
                c.execute(
                    "INSERT INTO jobs(id,user_id,kind,payload,status,available_at,lease_until,error,dedupe_key) VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        ident,
                        user,
                        "reply",
                        '{"private":"never expose"}',
                        status,
                        available,
                        lease,
                        "secret-error",
                        ident,
                    ),
                )
        response = await self.client.get("/api/runtime/diagnostics")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        pending = next(row for row in data["jobs"] if row["status"] == "pending")
        self.assertEqual(pending["total"], 2)
        self.assertEqual(pending["ready"], 1)
        self.assertGreaterEqual(pending["oldest_ready_seconds"], 19)
        self.assertLess(pending["oldest_ready_seconds"], 30)
        running = next(row for row in data["jobs"] if row["status"] == "running")
        self.assertEqual(running["expired_leases"], 1)
        for secret in ("never expose", "secret-error", "other-account", self.user):
            self.assertNotIn(secret, response.text)
        self.assertEqual(data["blocking"]["scope"], "process_event_loop")
        self.assertEqual(data["worker_heartbeat"]["status"], "unavailable")

    async def test_diagnostics_requires_authentication(self):
        self.client.headers.pop("Authorization")
        response = await self.client.get("/api/runtime/diagnostics")
        self.assertEqual(response.status_code, 401)
