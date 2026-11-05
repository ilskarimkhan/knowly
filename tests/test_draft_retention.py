"""Retention must not destroy messages that may still be safely retried."""

import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.db import db
from app.service import enqueue
from app.watch import redact_terminal_drafts, tick


class DraftRetention(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(
            os.environ,
            {"KNOWLY_DB": self.tmp.name + "/db", "KNOWLY_NODE_ROLE": "device"},
            clear=True,
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.user = str(uuid4())

    def test_bounded_cleanup_preserves_retryable_and_unrelated_jobs(self):
        with db(write=True) as c:
            for n in range(105):
                ident = enqueue(
                    c, self.user, "reply", {"text": "private"}, "agent-message:" + str(n)
                )
                c.execute(
                    "UPDATE jobs SET status=? WHERE id=?",
                    (("completed", "cancelled", "delivery_unknown")[n % 3], ident),
                )
            protected = []
            for status in ("pending", "running", "failed"):
                ident = enqueue(
                    c, self.user, "reply", {"text": "retain"}, "agent-message:retain-" + status
                )
                c.execute(
                    "UPDATE jobs SET status=?,error=? WHERE id=?",
                    (status, "OutboundDeferred", ident),
                )
                protected.append(ident)
            other = enqueue(c, self.user, "reply", {"text": "unrelated"}, "other-reply")
            c.execute("UPDATE jobs SET status='completed' WHERE id=?", (other,))
            self.assertEqual(redact_terminal_drafts(c), 100)
            self.assertEqual(redact_terminal_drafts(c), 5)
            self.assertEqual(redact_terminal_drafts(c), 0)
            for ident in protected + [other]:
                self.assertNotEqual(
                    c.execute("SELECT payload FROM jobs WHERE id=?", (ident,)).fetchone()[
                        "payload"
                    ],
                    "{}",
                )

    def test_periodic_worker_cleanup_redacts_historical_terminal_rows(self):
        with db(write=True) as c:
            ident = enqueue(
                c, self.user, "reply", {"text": "old private message"}, "agent-message:old"
            )
            c.execute("UPDATE jobs SET status='completed' WHERE id=?", (ident,))
        with patch("app.watch.draft_cleanup_due", return_value=True):
            tick()
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT payload FROM jobs WHERE id=?", (ident,)).fetchone()["payload"],
                "{}",
            )
