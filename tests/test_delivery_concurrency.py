"""A blocked delivery must spare another account without creating duplicate sends."""

import asyncio
import json
import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app import worker
from app.db import db
from app.security import encrypt
from tests import test_worker_reliability as fixtures


def source(user, channel):
    ident = str(uuid4())
    with db(write=True) as c:
        c.execute(
            "INSERT INTO sources VALUES(?,?,?,?)", (ident, user, "telegram", json.dumps([channel]))
        )
        c.execute(
            "INSERT INTO source_options VALUES(?,?,?,1)", (ident, user, json.dumps([channel]))
        )
        c.execute(
            "INSERT INTO source_secrets VALUES(?,?,?)",
            (ident, user, encrypt('{"bot_token":"synthetic"}')),
        )
    return ident


def payload(ident, channel, text):
    return {"source_id": ident, "channel_id": channel, "text": text}


def transport(handler):
    @asynccontextmanager
    async def client():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as connection:
            yield connection

    return patch("app.connectors.http_client", client)


async def stop(task):
    task.cancel()
    try:
        await asyncio.wait_for(task, 5)
    except asyncio.CancelledError:
        pass


async def parallel_delivery(case):
    other_source = source(case.other, "88")
    first = case.job("reply", payload=payload(case.source, "77", "slow"))
    second = case.job("reply", payload=payload(case.source, "77", "next"))
    other = case.job("reply", user=case.other, payload=payload(other_source, "88", "other"))
    entered, release, delivered, next_started = (asyncio.Event() for _ in range(4))
    calls = []

    async def respond(request):
        text = json.loads(request.content)["text"]
        calls.append(text)
        if text == "slow":
            entered.set()
            await release.wait()
        elif text == "other":
            delivered.set()
        elif text == "next":
            next_started.set()
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    # Independent test fixtures may share PG. Only our accounts are eligible;
    # unrelated historical watcher fixtures must not start real external work.
    with db(read_only=True) as c:
        excluded = tuple(
            row["user_id"]
            for row in c.execute(
                "SELECT DISTINCT user_id FROM jobs WHERE user_id NOT IN (?,?)",
                (case.user, case.other),
            ).fetchall()
        )
    original = worker.claim

    def claim(lane, exclude_users=()):
        return original(lane, (*excluded, *exclude_users))

    with (
        patch.dict(os.environ, {"KNOWLY_DELIVERY_CONCURRENCY": "2", "KNOWLY_TELEGRAM_TYPING": "0"}),
        transport(respond),
        patch.object(worker, "claim", claim),
        patch("app.watch.tick"),
        patch("app.watch.invalidate_legacy_plans"),
    ):
        pending = asyncio.create_task(worker.loop())
        try:
            await asyncio.wait_for(entered.wait(), 3)
            await asyncio.wait_for(delivered.wait(), 3)
            case.assertFalse(next_started.is_set())
            case.assertEqual(case.row(first)["status"], "running")
            case.assertFalse(release.is_set())
            release.set()
            async with asyncio.timeout(3):
                while any(
                    case.row(ident)["status"] != "completed" for ident in (first, second, other)
                ):
                    await asyncio.sleep(0.01)
        finally:
            release.set()
            await stop(pending)
    case.assertCountEqual(calls, ["slow", "next", "other"])
    case.assertLess(calls.index("slow"), calls.index("next"))


class DeliveryConcurrency(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.WorkerReliability.asyncSetUp
    asyncTearDown = fixtures.WorkerReliability.asyncTearDown
    job = fixtures.WorkerReliability.job
    row = fixtures.WorkerReliability.row

    async def test_other_account_finishes_while_own_reply_waits_for_active_send(self):
        await parallel_delivery(self)

    async def test_delivery_slots_are_bounded_across_many_accounts(self):
        users = [self.user, self.other, str(uuid4()), str(uuid4())]
        for user in users:
            self.job("reply", user=user)
        release, full = asyncio.Event(), asyncio.Event()
        active, peak, began = 0, 0, set()

        async def dispatch(job):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            began.add(job["user_id"])
            if active == 2:
                full.set()
            try:
                await release.wait()
                return {}
            finally:
                active -= 1

        with (
            patch.dict(os.environ, {"KNOWLY_DELIVERY_CONCURRENCY": "2"}),
            patch.object(worker, "dispatch", dispatch),
            patch("app.watch.tick"),
            patch("app.watch.invalidate_legacy_plans"),
        ):
            pending = asyncio.create_task(worker.loop())
            try:
                await asyncio.wait_for(full.wait(), 3)
                await asyncio.sleep(0.03)
                self.assertEqual(len(began), 2)
                self.assertEqual(peak, 2)
                release.set()
                async with asyncio.timeout(3):
                    while len(began) != 4:
                        await asyncio.sleep(0.01)
                self.assertLessEqual(peak, 2)
            finally:
                release.set()
                await stop(pending)

    async def test_shutdown_preserves_unknown_delivery_for_every_active_slot(self):
        other_source = source(self.other, "88")
        identifiers = [
            self.job("reply", payload=payload(self.source, "77", "one")),
            self.job("reply", user=self.other, payload=payload(other_source, "88", "two")),
        ]
        entered, full = [], asyncio.Event()

        async def respond(request):
            entered.append(json.loads(request.content)["text"])
            if len(entered) == 2:
                full.set()
            await asyncio.Future()

        with (
            patch.dict(
                os.environ,
                {"KNOWLY_DELIVERY_CONCURRENCY": "2", "KNOWLY_TELEGRAM_TYPING": "0"},
            ),
            transport(respond),
            patch("app.watch.tick"),
            patch("app.watch.invalidate_legacy_plans"),
        ):
            pending = asyncio.create_task(worker.loop())
            try:
                await asyncio.wait_for(full.wait(), 10)
            finally:
                await stop(pending)
        self.assertCountEqual(entered, ["one", "two"])
        for ident in identifiers:
            self.assertEqual(self.row(ident)["status"], "delivery_unknown")
            self.assertEqual(self.row(ident)["attempts"], 1)
        self.assertIsNone(worker.claim("fast"))

    async def test_invalid_delivery_capacity_does_not_start_an_unbounded_worker(self):
        for value in ("0", "5", "not-an-integer"):
            with patch.dict(os.environ, {"KNOWLY_DELIVERY_CONCURRENCY": value}):
                with self.assertRaises(ValueError):
                    await worker.loop()


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class DeliveryPostgreSQL(unittest.TestCase):
    job = fixtures.WorkerReliability.job
    row = fixtures.WorkerReliability.row

    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass.__func__(cls)

    def test_real_shared_store_and_wire_keep_own_order_without_blocking_other_account(self):
        self.user, self.other = str(uuid4()), str(uuid4())
        with patch.dict(
            os.environ,
            {
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "KNOWLY_DEPLOYMENT_ID": "delivery-" + str(uuid4()),
            },
        ):
            with db(write=True) as c:
                for user in (self.user, self.other):
                    c.execute("INSERT INTO users VALUES(?,?)", (user, user))
                    c.execute(
                        "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                        (user, "cloud", "adult", "KZ"),
                    )
            self.source = source(self.user, "77")
            try:
                asyncio.run(parallel_delivery(self))
            finally:
                with db(write=True) as c:
                    for user in (self.user, self.other):
                        c.execute("DELETE FROM jobs WHERE user_id=?", (user,))
