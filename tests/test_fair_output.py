"""Fair claims, shared output permits and safe rejection versus ambiguous delivery."""

import asyncio
import json
import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app import connectors, worker
from app.db import db
from app.outbound import OutboundDeferred, cooldown, reserve
from app.service import enqueue
from tests import test_worker_reliability as fixtures


class FairOutput(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.WorkerReliability.asyncSetUp
    asyncTearDown = fixtures.WorkerReliability.asyncTearDown
    job = fixtures.WorkerReliability.job
    row = fixtures.WorkerReliability.row

    def transport(self, handler):
        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as connection:
                yield connection

        return patch("app.connectors.http_client", client)

    async def test_backlogged_account_does_not_starve_other_account_lower_priority_jobs(self):
        for _ in range(5):
            self.job("chat")
        for _ in range(2):
            self.job("embed_chunk", user=self.other)
        order = []
        for _ in range(4):
            job = worker.claim("compute")
            order.append(job["user_id"])
            worker.complete(job, {})
        self.assertEqual(order, [self.user, self.other, self.user, self.other])
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM queue_turns WHERE lane='compute'").fetchone()[
                    "n"
                ],
                2,
            )

    async def test_service_fairness_is_independent_of_compute_and_internal_kind_priority(self):
        self.job("chat")
        for _ in range(3):
            self.job("delete_original")
        other = self.job("replan", user=self.other)
        first = worker.claim("service")
        worker.complete(first, {})
        self.assertEqual(worker.claim("service")["id"], other)
        self.assertEqual(worker.claim("compute")["user_id"], self.user)

    async def test_permits_are_shared_by_sends_and_edits_but_typing_is_separate(self):
        from app.telegram_activity import send_typing

        calls = []
        source = {"user_id": self.user, "platform": "telegram"}
        with (
            patch.dict(
                os.environ,
                {"KNOWLY_OUTBOUND_ACCOUNT_BURST": "2", "KNOWLY_OUTBOUND_ACCOUNT_PER_MINUTE": "1"},
            ),
            self.transport(
                lambda request: calls.append(request) or httpx.Response(200, json={"ok": True})
            ),
        ):
            await connectors.send_reply(source, {"bot_token": "test"}, "77", "first")
            await connectors.edit_telegram_message(
                source, {"bot_token": "test"}, "77", 1, "second", {}
            )
            with self.assertRaises(OutboundDeferred):
                await connectors.send_reply(source, {"bot_token": "test"}, "77", "blocked")
            self.assertEqual(len(calls), 2)
            self.assertEqual((await send_typing(self.user, self.source, "77"))["status"], "sent")
            self.assertEqual(len(calls), 3)
        with db(read_only=True) as c:
            data = json.dumps(
                [dict(row) for row in c.execute("SELECT * FROM outbound_limits").fetchall()]
            )
        self.assertNotIn("first", data)
        self.assertNotIn("bot_token", data)
        self.assertNotIn("telegram", data)

    async def test_reservation_denial_does_not_spend_other_scope_or_other_account_tokens(self):
        with patch.dict(
            os.environ,
            {"KNOWLY_OUTBOUND_ACCOUNT_BURST": "2", "KNOWLY_OUTBOUND_ACCOUNT_PER_MINUTE": "1"},
        ):
            reserve(self.user, "telegram", "one", 2)
            with self.assertRaises(OutboundDeferred):
                reserve(self.user, "telegram", "two")
            reserve(self.other, "telegram", "one", 2)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM outbound_limits WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                2,
            )

    async def test_explicit_429_is_deferred_but_a_later_ambiguous_timeout_is_not_retried(self):
        ident = self.job(
            "reply", payload={"source_id": self.source, "channel_id": "77", "text": "reply"}
        )
        calls = []
        with self.transport(
            lambda request: (
                calls.append(request)
                or httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 7}})
            )
        ):
            await worker.run_once("fast")
        row = self.row(ident)
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(len(calls), 1)
        with self.assertRaises(OutboundDeferred):
            reserve(self.user, "telegram", "another-chat")
        with db(write=True) as c:
            c.execute("UPDATE outbound_limits SET blocked_until=0,tokens=10")
            c.execute("UPDATE jobs SET available_at=0 WHERE id=?", (ident,))

        def timeout(request):
            calls.append(request)
            raise httpx.ReadTimeout("ambiguous", request=request)

        with self.transport(timeout):
            await worker.run_once("fast")
        self.assertEqual(self.row(ident)["status"], "delivery_unknown")
        self.assertIsNone(worker.claim("fast"))
        self.assertEqual(len(calls), 2)

    async def test_only_definitively_unsent_failed_replies_can_be_manually_retried(self):
        from app.queueing import retry

        ident = self.job("reply")
        with db(write=True) as c:
            c.execute("UPDATE jobs SET attempts=4 WHERE id=?", (ident,))
        claimed = worker.claim("fast")
        worker.fail(claimed, OutboundDeferred(1, charge_attempt=True))
        self.assertEqual(self.row(ident)["status"], "failed")
        with db(write=True) as c:
            self.assertEqual(retry(c, self.user, ident)["status"], "pending")
        with db(write=True) as c:
            c.execute("UPDATE jobs SET status='delivery_unknown' WHERE id=?", (ident,))
        with db(write=True) as c:
            with self.assertRaises(HTTPException) as caught:
                retry(c, self.user, ident)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_revocation_during_permit_wait_prevents_http_and_completes_as_discarded(self):
        ident = self.job(
            "reply", payload={"source_id": self.source, "channel_id": "77", "text": "private"}
        )
        entered, release = threading.Event(), threading.Event()
        original = reserve

        def delayed(*args, **kwargs):
            entered.set()
            if not release.wait(3):
                raise AssertionError("Permit watchdog expired")
            return original(*args, **kwargs)

        calls = []
        with (
            patch("app.outbound.reserve", delayed),
            self.transport(
                lambda request: calls.append(request) or httpx.Response(200, json={"ok": True})
            ),
        ):
            pending = asyncio.create_task(worker.run_once("fast"))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                with db(write=True) as c:
                    c.execute(
                        "UPDATE source_options SET enabled=0 WHERE source_id=?", (self.source,)
                    )
            finally:
                release.set()
                await pending
        self.assertEqual(calls, [])
        self.assertEqual(json.loads(self.row(ident)["result"])["status"], "discarded")

    async def test_guard_deferral_before_request_preserves_pending_job(self):
        from app.outbound import output_guard

        def defer():
            raise OutboundDeferred(60)

        calls = []
        with (
            output_guard(defer),
            self.transport(
                lambda request: calls.append(request) or httpx.Response(200, json={"ok": True})
            ),
        ):
            with self.assertRaises(OutboundDeferred) as caught:
                await connectors.send_reply(
                    {"user_id": self.user, "platform": "telegram"},
                    {"bot_token": "test"},
                    "77",
                    "reminder",
                )
        self.assertEqual(calls, [])
        self.assertEqual(caught.exception.retry_after, 60)
        self.assertFalse(caught.exception.charge_attempt)

    async def test_partial_legacy_keyboard_delivery_remains_unknown(self):
        ident = self.job(
            "reply",
            payload={
                "source_id": self.source,
                "channel_id": "77",
                "text": "reply",
                "reset_keyboard": True,
                "reply_markup": {
                    "inline_keyboard": [[{"text": "Menu", "callback_data": "k:menu"}]]
                },
            },
        )
        calls = []

        def respond(request):
            calls.append(request)
            return (
                httpx.Response(200, json={"ok": True})
                if len(calls) == 1
                else httpx.Response(429, json={"parameters": {"retry_after": 2}})
            )

        with self.transport(respond):
            await worker.run_once("fast")
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.row(ident)["status"], "delivery_unknown")

    async def test_whatsapp_and_teams_use_the_same_account_gate(self):
        calls = []

        def respond(request):
            calls.append(request)
            return httpx.Response(200, json={"access_token": "synthetic", "id": "ok"})

        with self.transport(respond), patch.dict(os.environ, {"META_GRAPH_VERSION": "v99.0"}):
            await connectors.send_reply(
                {"user_id": self.user, "platform": "whatsapp"},
                {"phone_number_id": "test", "access_token": "fake"},
                "recipient",
                "test",
            )
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO bot_routes VALUES(?,?,?,?)",
                    (self.source, self.user, "teams-chat", "https://smba.trafficmanager.net/test/"),
                )
            await connectors.send_teams_bot(
                {"user_id": self.user, "id": self.source, "platform": "ms_teams"},
                {"tenant_id": "test", "client_id": "test", "client_secret": "synthetic"},
                "teams-chat",
                "test",
            )
        self.assertEqual(len(calls), 3)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM outbound_limits WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                4,
            )

    async def test_account_erasure_removes_fairness_and_output_metadata(self):
        from app.privacy import erase_account, request_erasure

        self.job("study")
        worker.claim("compute")
        reserve(self.user, "telegram", "77")
        with db(write=True) as c:
            request_erasure(c, self.user)
        await erase_account(self.user)
        with db(read_only=True) as c:
            for table in ("queue_turns", "outbound_limits"):
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) AS n FROM " + table + " WHERE user_id=?", (self.user,)
                    ).fetchone()["n"],
                    0,
                )


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class FairOutputPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass.__func__(cls)

    def setUp(self):
        self.users = [str(uuid4()), str(uuid4())]
        with db(write=True) as c:
            for user in self.users:
                c.execute("INSERT INTO users VALUES(?,?)", (user, user))

    def tearDown(self):
        with db(write=True) as c:
            for user in self.users:
                for table in ("queue_turns", "outbound_limits", "jobs", "users"):
                    c.execute(
                        "DELETE FROM "
                        + table
                        + " WHERE "
                        + ("id" if table == "users" else "user_id")
                        + "=?",
                        (user,),
                    )

    def test_concurrent_replicas_cannot_double_spend_account_permits(self):
        barrier = threading.Barrier(2)

        def consume(channel):
            barrier.wait(3)
            try:
                reserve(self.users[0], "telegram", channel, 2)
                return True
            except OutboundDeferred:
                return False

        with (
            patch.dict(
                os.environ,
                {"KNOWLY_OUTBOUND_ACCOUNT_BURST": "2", "KNOWLY_OUTBOUND_ACCOUNT_PER_MINUTE": "1"},
            ),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            self.assertEqual(sum(pool.map(consume, ("one", "two"))), 1)

    def test_turns_persist_between_independent_claim_connections(self):
        with db(write=True) as c:
            for user, kind in zip(self.users, ("chat", "embed_chunk"), strict=True):
                for index in range(3):
                    enqueue(c, user, kind, {}, str(index))
            excluded = tuple(
                row["user_id"]
                for row in c.execute(
                    "SELECT DISTINCT user_id FROM jobs WHERE user_id NOT IN (?,?)",
                    tuple(self.users),
                ).fetchall()
            )
        order = []
        for _ in range(4):
            job = worker.claim("compute", excluded)
            order.append(job["user_id"])
            worker.complete(job, {})
        self.assertEqual(order, [self.users[0], self.users[1], self.users[0], self.users[1]])

    def test_cooldown_committing_during_reservation_is_not_overwritten(self):
        from app.db import Connection

        entered, release = threading.Event(), threading.Event()
        execute = Connection.execute
        user = self.users[0]
        reserve(user, "telegram", "chat")

        def delayed(connection, sql, args=()):
            if "tokens=excluded.tokens" in sql:
                entered.set()
                if not release.wait(3):
                    raise AssertionError("Reservation watchdog expired")
            return execute(connection, sql, args)

        with (
            patch.object(Connection, "execute", delayed),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            future = pool.submit(reserve, user, "telegram", "chat")
            try:
                self.assertTrue(entered.wait(2))
                cooldown(user, "telegram", "chat", "message", 30)
            finally:
                release.set()
            with self.assertRaises(OutboundDeferred):
                future.result(timeout=3)
        with self.assertRaises(OutboundDeferred):
            reserve(user, "telegram", "chat")

    def test_metadata_tables_are_backend_only(self):
        with db(read_only=True) as c:
            rows = c.execute(
                "SELECT relname,relrowsecurity,has_table_privilege('authenticated',oid,'SELECT') AS readable FROM pg_class WHERE oid IN ('public.queue_turns'::regclass,'public.outbound_limits'::regclass)"
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["relrowsecurity"] and not row["readable"] for row in rows))
