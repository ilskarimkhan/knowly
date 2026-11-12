"""Expired workers must not commit results or initiate messenger output."""

import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from app import worker
from app.db import db
from app.models import Message
from app.outbound import OutboundDeferred, outgoing, preflight
from app.service import enqueue, ingest_message
from tests import test_connector_regressions as fixture


class LeaseFencing(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source

    async def asyncSetUp(self):
        await fixture.ConnectorRegressions.asyncSetUp(self)
        self.bot, _ = await self.source("telegram", ["77", "-456"])
        with db(write=True) as c:
            c.execute(
                "UPDATE source_options SET agent_channels=? WHERE source_id=?",
                (json.dumps(["77"]), self.bot),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )

    def job(self, kind, payload=None):
        with db(write=True) as c:
            return enqueue(c, self.user, kind, payload or {}, str(uuid4()))

    def expire(self, ident):
        with db(write=True) as c:
            c.execute("UPDATE jobs SET lease_until=0 WHERE id=?", (ident,))

    def row(self, ident):
        with db(read_only=True) as c:
            return dict(c.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone())

    async def test_expired_lease_cannot_complete_fail_or_interrupt_before_reclaim(self):
        ident = self.job("study")
        stale = worker.claim("work")
        self.expire(ident)
        self.assertFalse(worker.complete(stale, {"status": "done"}))
        self.assertFalse(worker.fail(stale, RuntimeError("stale")))
        self.assertFalse(worker.fail(stale, OutboundDeferred(5, charge_attempt=True)))
        worker.interrupted(stale)
        self.assertEqual(self.row(ident)["status"], "running")
        current = worker.claim("work")
        self.assertEqual(current["id"], ident)
        self.assertNotEqual(current["lease_token"], stale["lease_token"])
        self.assertTrue(worker.complete(current, {"status": "done"}))

    async def test_expired_reply_cannot_start_sending_and_is_not_replayed(self):
        ident = self.job("reply")
        sent = []
        source = {"id": self.bot, "user_id": self.user, "platform": "telegram"}

        async def dispatch(job):
            self.expire(job["id"])
            async with outgoing(source, "77"):
                await preflight()
                sent.append("network")
            return {"status": "sent"}

        with patch.object(worker, "dispatch", dispatch):
            self.assertTrue(await worker.run_once("fast"))
        self.assertEqual(sent, [])
        self.assertEqual(self.row(ident)["status"], "running")
        self.assertIsNone(worker.claim("fast"))
        self.assertEqual(self.row(ident)["status"], "delivery_unknown")

    async def test_expired_source_search_worker_cannot_enqueue_a_reply(self):
        message = ingest_message(
            self.bot,
            Message(event_id="source-search-test", channel_id="77", text="/sources алгебра"),
            self.user,
        )
        job = worker.claim("work")
        self.assertEqual(job["id"], message["job_id"])
        self.expire(job["id"])
        self.assertEqual((await worker.dispatch(job))["status"], "discarded")
        with db(read_only=True) as c:
            result = c.execute(
                "SELECT id FROM jobs WHERE user_id=? AND dedupe_key=?",
                (self.user, "reply:source:" + message["id"]),
            ).fetchone()
        self.assertIsNone(result)
