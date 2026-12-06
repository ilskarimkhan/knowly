import asyncio
import hashlib
import json
import os
import signal
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app import worker
from app.db import db
from app.security import encrypt
from app.service import enqueue


class WorkerReliability(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()
        self.user, self.other, self.source = (str(uuid4()) for _ in range(3))
        with db(write=True) as c:
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
                c.execute(
                    "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                    (user, "cloud", "adult", "KZ"),
                )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source, self.user, "telegram", '["77"]'),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)", (self.source, self.user, '["77"]')
            )
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (self.source, self.user, encrypt('{"bot_token":"test"}')),
            )

    async def asyncTearDown(self):
        import app.service as _svc
        from app.db_pool import close_pools

        _svc._LAST_ENQUEUE_TS = 0.0
        close_pools()
        self.env.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    def job(self, kind="study", user=None, payload=None):
        with db(write=True) as c:
            return enqueue(c, user or self.user, kind, payload or {}, str(uuid4()))

    def row(self, ident):
        with db(read_only=True) as c:
            return dict(c.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone())

    async def test_account_compute_lease_serializes_independent_consumers(self):
        first, second = self.job(), self.job()
        other = self.job(user=self.other)
        fast = self.job("telegram_ui")
        self.assertEqual(worker.claim("work")["id"], first)
        self.assertEqual(worker.claim("work")["id"], other)
        self.assertIsNone(worker.claim("work"))
        self.assertEqual(worker.claim("fast")["id"], fast)
        with db(write=True) as c:
            c.execute("UPDATE jobs SET status='completed' WHERE id=?", (first,))
        self.assertEqual(worker.claim("work")["id"], second)

    async def test_heartbeat_keeps_long_job_from_being_reclaimed(self):
        first, second = self.job(), self.job()
        started, release = asyncio.Event(), asyncio.Event()

        async def work(job):
            started.set()
            await release.wait()
            return {"status": "done"}

        with (
            # Leave enough scheduling margin for shared CI runners while still
            # waiting longer than the initial lease before attempting a claim.
            patch.object(worker, "LEASE_SECONDS", 1.0),
            patch.object(worker, "HEARTBEAT_SECONDS", 0.05),
            patch.object(worker, "dispatch", work),
        ):
            pending = asyncio.create_task(worker.run_once("work"))
            try:
                await asyncio.wait_for(started.wait(), 2)
                await asyncio.sleep(1.2)
                self.assertIsNone(worker.claim("work"))
                self.assertGreater(self.row(first)["lease_until"], time.time())
            finally:
                release.set()
                await pending
        self.assertEqual(self.row(first)["status"], "completed")
        self.assertEqual(worker.claim("work")["id"], second)

    async def test_lost_lease_cancels_async_work_without_resurrecting_cancelled_job(self):
        ident = self.job()
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def work(job):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        with (
            patch.object(worker, "HEARTBEAT_SECONDS", 0.01),
            patch.object(worker, "dispatch", work),
        ):
            pending = asyncio.create_task(worker.run_once("work"))
            await asyncio.wait_for(started.wait(), 2)
            with db(write=True) as c:
                c.execute("UPDATE jobs SET status='cancelled' WHERE id=?", (ident,))
            await asyncio.wait_for(pending, 2)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(self.row(ident)["status"], "cancelled")

    async def test_old_lease_cannot_renew_complete_or_fail_a_new_owner(self):
        ident = self.job()
        old = worker.claim("work")
        with db(write=True) as c:
            c.execute("UPDATE jobs SET lease_until=0 WHERE id=?", (ident,))
        new = worker.claim("work")
        self.assertNotEqual(old["lease_token"], new["lease_token"])
        self.assertFalse(worker.renew_lease(old))
        self.assertTrue(worker.renew_lease(new))
        worker.complete(old, {"status": "stale"})
        worker.fail(old, RuntimeError("stale error"))
        self.assertEqual(self.row(ident)["status"], "running")
        self.assertEqual(self.row(ident)["lease_token"], new["lease_token"])

    async def test_shutdown_requeues_idempotent_work_and_preserves_effect_receipt(self):
        ident = self.job("telegram_ui")
        started = asyncio.Event()

        async def work(job):
            with db(write=True) as c:
                c.execute(
                    "UPDATE jobs SET result=? WHERE id=?", ('{"telegram_ui_effect":true}', ident)
                )
            started.set()
            await asyncio.Future()

        with patch.object(worker, "dispatch", work):
            pending = asyncio.create_task(worker.run_once("fast"))
            await asyncio.wait_for(started.wait(), 2)
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        row = self.row(ident)
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["attempts"], 0)
        self.assertEqual(json.loads(row["result"]), {"telegram_ui_effect": True})
        self.assertGreater(row["available_at"], time.time() + 20)

    async def test_shutdown_never_requeues_an_inflight_outbound_send(self):
        ident = self.job("reply")
        started = asyncio.Event()

        async def work(job):
            started.set()
            await asyncio.Future()

        with patch.object(worker, "dispatch", work):
            pending = asyncio.create_task(worker.run_once("fast"))
            await asyncio.wait_for(started.wait(), 2)
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        self.assertEqual(self.row(ident)["status"], "delivery_unknown")
        self.assertIsNone(worker.claim("fast"))

    @unittest.skipUnless(os.name == "posix", "POSIX worker signal handling")
    async def test_real_sigterm_exits_cleanly_and_recovers_running_job(self):
        ident = self.job("telegram_ui")
        script = """
import asyncio
from unittest.mock import patch
from app import worker
async def dispatch(job):
    print('started', flush=True)
    await asyncio.Future()
async def core(once=False):
    await worker.run_once('fast')
    await asyncio.Future()
with patch.object(worker, 'dispatch', dispatch), patch.object(worker, 'loop', core):
    asyncio.run(worker.serve())
"""
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            self.assertEqual(await asyncio.wait_for(child.stdout.readline(), 3), b"started\n")
            child.send_signal(signal.SIGTERM)
            _, error = await asyncio.wait_for(child.communicate(), 3)
            self.assertEqual(child.returncode, 0, error.decode())
            self.assertEqual(self.row(ident)["status"], "pending")
            self.assertEqual(self.row(ident)["error"], "WorkerInterrupted")
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()

    async def test_ambiguous_reply_is_not_retried(self):
        ident = self.job("reply")
        with patch.object(worker, "dispatch", AsyncMock(side_effect=TimeoutError)):
            await worker.run_once("fast")
        self.assertEqual(self.row(ident)["status"], "delivery_unknown")
        self.assertIsNone(worker.claim("fast"))

    async def test_final_erasure_crash_marks_receipt_failed_and_keeps_access_revoked(self):
        ident = self.job("erase_account")
        with db(write=True) as c:
            c.execute(
                "UPDATE jobs SET status='running',attempts=5,lease_until=0 WHERE id=?", (ident,)
            )
            c.execute(
                "INSERT INTO account_erasure VALUES(?,?,?,NULL)", (self.user, "pending", "now")
            )
        self.assertIsNone(worker.claim("work"))
        self.assertEqual(self.row(ident)["status"], "failed")
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT status FROM account_erasure WHERE user_id=?", (self.user,)
                ).fetchone()["status"],
                "failed",
            )

    async def test_slow_replan_does_not_freeze_fast_delivery(self):
        started, release = threading.Event(), threading.Event()
        reply_started = asyncio.Event()

        def slow(user, payload):
            started.set()
            if not release.wait(3):
                raise RuntimeError("Test did not release replan")
            return {"status": "unchanged"}

        async def sent(*args, **kwargs):
            reply_started.set()
            return {"status": "sent"}

        self.job("replan", payload={"plan_id": "test"})
        with (
            patch.object(worker, "rebuild_plan", slow),
            patch("app.connectors.send_reply", side_effect=sent),
        ):
            plan = asyncio.create_task(worker.run_once("work"))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                self.assertFalse(plan.done())
                self.job(
                    "reply", payload={"source_id": self.source, "channel_id": "77", "text": "menu"}
                )
                await asyncio.wait_for(worker.run_once("fast"), 1)
                self.assertTrue(reply_started.is_set())
                self.assertFalse(release.is_set())
            finally:
                release.set()
                await plan

    async def test_local_mode_blocks_legacy_keyboard_clear_and_queued_reply(self):
        with db(write=True) as c:
            c.execute("UPDATE runtime_preferences SET mode='local' WHERE user_id=?", (self.user,))
        payload = {
            "source_id": self.source,
            "channel_id": "77",
            "message_id": 123,
            "text": "private",
        }
        with (
            patch("app.connectors.clear_telegram_buttons", AsyncMock()) as clear,
            patch("app.connectors.send_reply", AsyncMock()) as sent,
        ):
            for kind in ("telegram_edit", "reply"):
                result = await worker.dispatch(
                    {"user_id": self.user, "kind": kind, "payload": json.dumps(payload)}
                )
                self.assertEqual(result["status"], "discarded")
            clear.assert_not_called()
            sent.assert_not_called()

    async def test_disabled_or_foreign_subscription_is_not_renewed(self):
        with db(write=True) as c:
            c.execute("UPDATE sources SET platform='ms_teams' WHERE id=?", (self.source,))
            c.execute(
                "INSERT INTO subscriptions VALUES(?,?,?,?)",
                ("subscription", self.user, self.source, time.time()),
            )
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.source,))
        payload = {"source_id": self.source, "subscription_id": "subscription"}
        with patch("app.connectors.renew_teams", AsyncMock()) as renew:
            for user in (self.user, self.other):
                self.assertEqual(
                    (
                        await worker.dispatch(
                            {"user_id": user, "kind": "renew", "payload": json.dumps(payload)}
                        )
                    )["status"],
                    "discarded",
                )
            renew.assert_not_called()

    async def test_enabled_teams_renewal_saves_provider_expiry(self):
        from datetime import datetime

        with db(write=True) as c:
            c.execute("UPDATE sources SET platform='ms_teams' WHERE id=?", (self.source,))
            c.execute(
                "INSERT INTO subscriptions VALUES(?,?,?,?)",
                ("subscription", self.user, self.source, 100),
            )
        payload = {"source_id": self.source, "subscription_id": "subscription"}
        expiry = "2030-01-10T18:00:00+00:00"
        with patch(
            "app.connectors.renew_teams", AsyncMock(return_value={"expirationDateTime": expiry})
        ) as renew:
            self.assertEqual(
                (
                    await worker.dispatch(
                        {"user_id": self.user, "kind": "renew", "payload": json.dumps(payload)}
                    )
                )["status"],
                "renewed",
            )
            renew.assert_awaited_once()
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT expires_at FROM subscriptions WHERE id=?", ("subscription",)
                ).fetchone()["expires_at"],
                datetime.fromisoformat(expiry).timestamp(),
            )

    async def test_watch_recovers_terminal_jobs_without_busy_retry_or_duplicate_pending(self):
        from app.watch import schedule

        with db(write=True) as c:
            old = enqueue(c, self.user, "renew", {}, "renew:subscription:100")
            c.execute(
                "UPDATE jobs SET status='failed',available_at=? WHERE id=?",
                (time.time() - 600, old),
            )
            schedule(c, self.user, "renew", {}, "renew:subscription:100")
            schedule(c, self.user, "renew", {}, "renew:subscription:100")
            rows = c.execute(
                "SELECT * FROM jobs WHERE user_id=? AND kind='renew' ORDER BY available_at",
                (self.user,),
            ).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["status"], "failed")
            self.assertEqual(rows[1]["status"], "pending")
            c.execute("UPDATE jobs SET status='failed' WHERE id=?", (rows[1]["id"],))
            schedule(c, self.user, "renew", {}, "renew:subscription:100")
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM jobs WHERE kind='renew'").fetchone()["n"], 2
            )
            c.execute(
                "UPDATE jobs SET available_at=? WHERE id=?", (time.time() - 600, rows[1]["id"])
            )
            # A new bucket after cooldown retries again, retaining both receipts.
            with patch("app.watch.time.time", return_value=time.time() + 301):
                schedule(c, self.user, "renew", {}, "renew:subscription:100")
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM jobs WHERE kind='renew'").fetchone()["n"], 3
            )

    def test_enqueue_monotonic_available_at_under_rapid_calls(self):
        """20 rapid back-to-back enqueue calls receive strictly increasing available_at values."""
        job_ids = []
        with db(write=True) as c:
            for i in range(20):
                jid = enqueue(c, self.user, "reply", {"index": i}, f"mono-test:{i}")
                job_ids.append(jid)

        timestamps = []
        with db(read_only=True) as c:
            for jid in job_ids:
                row = c.execute("SELECT available_at FROM jobs WHERE id=?", (jid,)).fetchone()
                timestamps.append(row["available_at"])

        self.assertEqual(len(timestamps), 20)
        try:
            for i in range(len(timestamps) - 1):
                self.assertLess(
                    timestamps[i],
                    timestamps[i + 1],
                    f"available_at at index {i} ({timestamps[i]}) not strictly less than index {i + 1} ({timestamps[i + 1]})",
                )
        finally:
            with db(write=True) as c:
                for jid in job_ids:
                    c.execute("DELETE FROM jobs WHERE id=?", (jid,))

    def test_check_target_for_changes_fetch_failure_guard(self):
        """When fetch fails (httpx.ConnectError), check_target_for_changes returns changed=False, fetch_error=...

        and does NOT overwrite last_hash or insert a false diff.
        """
        from app.web_watcher import (
            check_target_for_changes,
            create_watch_target,
        )

        with db(write=True) as c:
            target = create_watch_target(
                c, self.user, "https://example.com/schedule", title="Расписание"
            )
            target_id = target["id"]
            init_res = check_target_for_changes(
                c, self.user, target_id, mock_html="<html><body>Initial schedule</body></html>"
            )
            self.assertFalse(init_res.get("changed", False))
            baseline_row = c.execute(
                "SELECT last_hash FROM web_watcher_targets WHERE id=?", (target_id,)
            ).fetchone()
            baseline_hash = baseline_row["last_hash"]
            self.assertTrue(bool(baseline_hash))

            def _fail_handler(request):
                raise httpx.ConnectError("Connection refused by test mock", request=request)

            mock_transport = httpx.MockTransport(_fail_handler)
            failing_client = httpx.Client(transport=mock_transport)

            res = check_target_for_changes(c, self.user, target_id, http_client=failing_client)
            self.assertFalse(res.get("changed", True))
            self.assertIn("fetch_error", res)

            after_row = c.execute(
                "SELECT last_hash FROM web_watcher_targets WHERE id=?", (target_id,)
            ).fetchone()
            self.assertEqual(after_row["last_hash"], baseline_hash)

            changes_count = c.execute(
                "SELECT count(*) AS cnt FROM web_watcher_changes WHERE target_id=?", (target_id,)
            ).fetchone()["cnt"]
            self.assertEqual(changes_count, 0)

    def test_poll_due_watch_targets_selection(self):
        """poll_due_watch_targets selects due and uninitialized targets, and skips fresh ones."""
        from app.web_watcher import create_watch_target, poll_due_watch_targets

        with db(write=True) as c:
            t1 = create_watch_target(c, self.user, "https://example.com/site1", interval_hours=1)
            t2 = create_watch_target(c, self.user, "https://example.com/site2", interval_hours=1)
            c.execute(
                "UPDATE web_watcher_targets SET last_checked_at=?, last_hash='hash2' WHERE id=?",
                ("2026-11-18T10:00:00+00:00", t2["id"]),
            )
            t3 = create_watch_target(c, self.user, "https://example.com/site3", interval_hours=1)
            c.execute(
                "UPDATE web_watcher_targets SET last_checked_at=?, last_hash='hash3' WHERE id=?",
                ("2026-11-18T11:50:00+00:00", t3["id"]),
            )
            t4 = create_watch_target(c, self.user, "https://example.com/site4", interval_hours=1)
            c.execute(
                "UPDATE web_watcher_targets SET status='paused' WHERE id=?",
                (t4["id"],),
            )

            now_dt = datetime(2026, 11, 18, 12, 0, 0, tzinfo=timezone.utc)
            now_ts = now_dt.timestamp()

            with patch(
                "app.web_watcher.fetch_page_content",
                return_value=("Sample text", "<html></html>", None),
            ):
                polled = poll_due_watch_targets(c, now_ts=now_ts)

            polled_ids = [p["target_id"] for p in polled]
            self.assertIn(t1["id"], polled_ids)
            self.assertIn(t2["id"], polled_ids)
            self.assertNotIn(t3["id"], polled_ids)
            self.assertNotIn(t4["id"], polled_ids)

    def test_followup_engine_timezone_boundary_across_utc_midnight(self):
        """followup_engine dedupe key uses local timezone date across UTC midnight boundary."""
        from app.followup_engine import followup_alerts_due, tick_followups
        from app.provenance import add_origins

        with db(write=True) as c:
            c.execute(
                "INSERT OR REPLACE INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "Asia/Almaty"),
            )
            task_id = str(uuid4())
            dl_iso = "2026-11-18T20:00:00+00:00"
            c.execute(
                "INSERT INTO tasks (id, user_id, title, deadline, minutes) "
                "VALUES (?, ?, 'Ночной дедлайн', ?, 30)",
                (task_id, self.user, dl_iso),
            )
            c.execute(
                "INSERT INTO task_details (task_id, user_id, subject, status) "
                "VALUES (?, ?, 'Физика', 'scheduled')",
                (task_id, self.user),
            )
            add_origins(
                c, self.user, "task", task_id, [{"kind": "user", "id": task_id, "scope": "source"}]
            )

            now_ts = datetime(2026, 11, 18, 20, 30, 0, tzinfo=timezone.utc).timestamp()

            with patch("app.followup_engine.in_quiet", return_value=False):
                due_tasks = followup_alerts_due(c, self.user, now=now_ts)
                self.assertEqual(len(due_tasks), 1)

                enqueued = tick_followups(c, now=now_ts)
                self.assertGreaterEqual(enqueued, 1)

                job_row = c.execute(
                    "SELECT dedupe_key, payload FROM jobs WHERE user_id=? AND dedupe_key LIKE 'proactive-followup:%'",
                    (self.user,),
                ).fetchone()
                self.assertIsNotNone(job_row)
                self.assertIn("2026-11-19", job_row["dedupe_key"])

                due_again = followup_alerts_due(c, self.user, now=now_ts)
                self.assertEqual(len(due_again), 0)

    async def test_send_reply_entity_clamping_at_4000_chars(self):
        """Entities beyond 4000 chars are dropped and entities spanning across 4000 are clamped."""
        from app.connectors import send_reply

        long_text = "A" * 4500
        entities = [
            {"type": "bold", "offset": 100, "length": 10},
            {"type": "italic", "offset": 3995, "length": 20},
            {"type": "code", "offset": 4100, "length": 15},
        ]

        sent_payloads = []

        async def mock_request_json(method, url, _outbound=False, json=None):
            sent_payloads.append(json)
            return {"ok": True, "result": {"message_id": 1}}

        with patch("app.connectors.request_json", mock_request_json):
            source_dict = {"platform": "telegram", "user_id": self.user}
            creds = {"bot_token": "mock_token"}
            await send_reply(source_dict, creds, "12345", long_text, entities=entities)

        self.assertEqual(len(sent_payloads), 1)
        payload = sent_payloads[0]
        self.assertEqual(len(payload["text"]), 4000)
        sent_entities = payload.get("entities", [])
        self.assertEqual(len(sent_entities), 2)
        self.assertEqual(sent_entities[0]["offset"], 100)
        self.assertEqual(sent_entities[0]["length"], 10)
        self.assertEqual(sent_entities[1]["offset"], 3995)
        self.assertEqual(sent_entities[1]["length"], 5)
        for ent in sent_entities:
            self.assertLessEqual(ent["offset"] + ent["length"], 4000)


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class WorkerPostgres(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass.__func__(cls)

    def test_simultaneous_account_claims_cannot_both_start_compute(self):
        from app.db import Connection

        user = str(uuid4())
        with db(write=True) as c:
            c.execute("INSERT INTO users VALUES(?,?)", (user, user))
            first = enqueue(c, user, "study", {}, "first")
            second = enqueue(c, user, "study", {}, "second")
            excluded = tuple(
                row["user_id"]
                for row in c.execute(
                    "SELECT DISTINCT user_id FROM jobs WHERE user_id<>?", (user,)
                ).fetchall()
            )
        barrier = threading.Barrier(2)
        original = Connection.execute

        def simultaneous(connection, sql, args=()):
            if sql.startswith("SELECT pg_try_advisory_xact_lock"):
                barrier.wait(timeout=3)
            return original(connection, sql, args)

        with (
            patch.object(Connection, "execute", simultaneous),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            claimed = list(pool.map(lambda _: worker.claim("work", excluded), range(2)))
        active = [job for job in claimed if job]
        self.assertEqual(len(active), 1)
        self.assertIn(active[0]["id"], (first, second))
        self.assertIsNone(worker.claim("work", excluded))
