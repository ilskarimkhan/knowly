"""Regression cases for immutable plan history and canonical source revisions."""

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from app.db import db, revision
from app.models import Message, Task
from app.service import add_task, ingest_message, set_status
from app.watch import historical_plan, invalidate_legacy_plans, tick
from app.worker import rebuild_plan


class Stage1History(unittest.TestCase):
    def backend_settings(self):
        return {
            "KNOWLY_AUTH_MODE": "local",
            "KNOWLY_MODE": "local",
            "KNOWLY_NODE_ROLE": "device",
        }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                **self.backend_settings(),
            },
            clear=True,
        )
        self.env.start()
        self.user, self.source = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute("INSERT INTO users VALUES(?,?)", (self.user, "history-" + self.user))
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source, self.user, "telegram", '["a","b"]'),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,?)", (self.source, self.user, "[]", 1)
            )

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def candidate(self, event, stamp="2030-01-07T10:00:00+00:00", channel="a", external="same"):
        message = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (message, self.user, self.source, event, event),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (message, self.user, channel, external, stamp, "source"),
            )
            return add_task(
                c,
                self.user,
                Task(
                    title=event,
                    duration_minutes=30,
                    deadline="2030-01-10T18:00:00Z",
                    message_id=message,
                ),
                "needs_review",
            )

    def accept(self, ident):
        with db(write=True) as c:
            set_status(c, self.user, ident, "scheduled")

    def statuses(self):
        with db() as c:
            return {
                r["task_id"]: r["status"]
                for r in c.execute(
                    "SELECT task_id,status FROM task_details WHERE user_id=?", (self.user,)
                ).fetchall()
            }

    def reject(self, ident):
        before = self.statuses()
        with db() as c:
            before_revision = revision(c, self.user)
        with self.assertRaises(HTTPException) as error:
            self.accept(ident)
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.statuses(), before)
        with db() as c:
            self.assertEqual(revision(c, self.user), before_revision)

    def test_same_second_edit_cannot_be_replaced_by_old_confirmation(self):
        old, edited = self.candidate("99"), self.candidate("100")
        self.accept(edited)
        self.reject(old)
        self.accept(edited)  # A repeated confirmation cannot resurrect the old task.
        self.assertEqual(self.statuses(), {old: "cancelled", edited: "scheduled"})

    def test_shuffled_delivery_and_offsets_use_provider_order(self):
        edited = self.candidate("100", "2030-01-07T15:00:00+05:00")
        old = self.candidate("99")  # The original arrived after its edit.
        self.reject(old)
        self.accept(edited)
        self.assertEqual(self.statuses(), {old: "cancelled", edited: "scheduled"})

    def test_newer_timestamp_wins_over_event_identifier(self):
        old = self.candidate("100", "2030-01-07T09:00:00+00:00")
        newer = self.candidate("99")
        self.reject(old)
        self.accept(newer)
        self.assertEqual(self.statuses()[newer], "scheduled")

    def test_opaque_or_nontelegram_equal_timestamp_is_ambiguous(self):
        one, two = self.candidate("opaque-a"), self.candidate("opaque-b")
        self.reject(one)
        self.reject(two)
        with db(write=True) as c:
            c.execute("UPDATE sources SET platform='ms_teams' WHERE id=?", (self.source,))
            c.execute(
                "UPDATE messages SET event_id='99' WHERE event_id='opaque-a' AND user_id=?",
                (self.user,),
            )
            c.execute(
                "UPDATE messages SET event_id='100' WHERE event_id='opaque-b' AND user_id=?",
                (self.user,),
            )
        self.reject(one)
        self.reject(two)

    def test_channel_and_external_id_scope_do_not_cancel_other_assignments(self):
        one = self.candidate("1")
        other_channel = self.candidate("2", channel="b")
        other_message = self.candidate("3", external="different")
        for ident in (one, other_channel, other_message):
            self.accept(ident)
        self.assertEqual(set(self.statuses().values()), {"scheduled"})

    def test_completed_work_is_preserved_when_source_is_revised(self):
        old = self.candidate("1")
        self.accept(old)
        with db(write=True) as c:
            set_status(c, self.user, old, "completed")
        new = self.candidate("2")
        self.accept(new)
        self.assertEqual(self.statuses(), {old: "completed", new: "scheduled"})

    def test_invalid_legacy_timestamp_does_not_guess_source_order(self):
        old, new = self.candidate("1"), self.candidate("2", "unparseable")
        self.reject(old)
        self.reject(new)

    def test_confirmation_waits_for_incoming_source_revision_transaction(self):
        old = self.candidate("1")
        inserted, release, confirming = Event(), Event(), Event()

        @contextmanager
        def delayed_commit(*args, **kwargs):
            with db(*args, **kwargs) as c:
                yield c
                inserted.set()
                if not release.wait(5):
                    raise RuntimeError("Test did not release the source transaction")

        def accept_old():
            confirming.set()
            try:
                self.accept(old)
            except HTTPException as error:
                return error.status_code
            return 200

        body = Message(
            event_id="2",
            external_id="same",
            channel_id="a",
            text="Corrected assignment",
            occurred_at="2030-01-07T10:00:00Z",
        )
        with patch("app.service.db", delayed_commit), ThreadPoolExecutor(2) as pool:
            writer = pool.submit(ingest_message, self.source, body, self.user)
            try:
                self.assertTrue(inserted.wait(5))
                confirmation = pool.submit(accept_old)
                self.assertTrue(confirming.wait(5))
                with self.assertRaises(TimeoutError):
                    confirmation.result(timeout=0.2)
            finally:
                release.set()
            self.assertEqual(writer.result(timeout=5)["status"], "accepted")
            self.assertEqual(confirmation.result(timeout=5), 409)
        self.assertEqual(self.statuses()[old], "needs_review")

    def saved(self, day, *, engine=2, zone="Pacific/Kiritimati"):
        ident = str(uuid4())
        content = json.dumps(
            {
                "timezone": zone,
                "engine_version": engine,
                "steps": [{"task_id": "past-work", "duration_minutes": 30}],
            }
        )
        with db(write=True) as c:
            current = revision(c, self.user)
            c.execute(
                "INSERT INTO plans VALUES(?,?,?,?,?,?)",
                (ident, self.user, day, 1, current - 1, content),
            )
        return ident

    def test_watcher_preserves_past_in_snapshot_timezone(self):
        # UTC still says Jan 7, but Kiritimati has crossed into Jan 8.
        past = self.saved("2030-01-07")
        today = self.saved("2030-01-08")
        future = self.saved("2030-01-09")
        with patch("app.watch.datetime") as clock:
            clock.now.return_value = datetime(2030, 1, 7, 10, 30, tzinfo=timezone.utc)
            tick()
        with db() as c:
            payloads = [
                json.loads(r["payload"])["plan_id"]
                for r in c.execute(
                    "SELECT payload FROM jobs WHERE kind='replan' AND user_id=?", (self.user,)
                ).fetchall()
            ]
        self.assertEqual(set(payloads), {today, future})
        self.assertNotIn(past, payloads)

    def test_pending_old_replan_cannot_overwrite_history_after_midnight(self):
        ident = self.saved("2030-01-07")
        with db() as c:
            before = dict(c.execute("SELECT * FROM plans WHERE id=?", (ident,)).fetchone())
        with patch("app.watch.datetime") as clock, patch("app.service.preview") as preview:
            clock.now.return_value = datetime(2030, 1, 7, 10, 30, tzinfo=timezone.utc)
            result = rebuild_plan(self.user, {"plan_id": ident})
            self.assertEqual(result["status"], "historical")
            preview.assert_not_called()
        with db() as c:
            self.assertEqual(
                dict(c.execute("SELECT * FROM plans WHERE id=?", (ident,)).fetchone()), before
            )

    def test_legacy_invalidation_changes_only_active_days(self):
        past = self.saved("2030-01-07", engine=1)
        today = self.saved("2030-01-08", engine=1)
        with db() as c:
            before = dict(c.execute("SELECT * FROM plans WHERE id=?", (past,)).fetchone())
        with patch("app.watch.datetime") as clock:
            clock.now.return_value = datetime(2030, 1, 7, 10, 30, tzinfo=timezone.utc)
            invalidate_legacy_plans()
        with db() as c:
            self.assertEqual(
                dict(c.execute("SELECT * FROM plans WHERE id=?", (past,)).fetchone()), before
            )
            self.assertEqual(
                c.execute("SELECT base_revision FROM plans WHERE id=?", (today,)).fetchone()[
                    "base_revision"
                ],
                -1,
            )

    def test_current_and_future_jobs_still_rebuild(self):
        for day in ("2030-01-08", "2030-01-09"):
            ident = self.saved(day)
            with (
                patch("app.watch.datetime") as clock,
                patch(
                    "app.service.preview", return_value={"steps": [], "engine_version": 2}
                ) as preview,
            ):
                clock.now.return_value = datetime(2030, 1, 7, 10, 30, tzinfo=timezone.utc)
                result = rebuild_plan(self.user, {"plan_id": ident})
                self.assertEqual(result, {"status": "rebuilt", "version": 2})
                self.assertEqual(preview.call_args.args[2].isoformat(), day)

    def test_unverifiable_legacy_snapshot_is_immutable(self):
        row = {"plan_date": "2030-01-07", "content": "{}"}
        with db() as c:
            self.assertTrue(historical_plan(c, self.user, row))
        row["content"] = '{"timezone":"Invalid/Zone"}'
        with db() as c:
            self.assertTrue(historical_plan(c, self.user, row))


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class Stage1HistoryPostgreSQL(Stage1History):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()

    def backend_settings(self):
        return {
            "DATABASE_URL": os.environ["KNOWLY_TEST_POSTGRES"],
            "KNOWLY_AUTH_MODE": "local",
            "KNOWLY_MODE": "cloud",
            "KNOWLY_NODE_ROLE": "server",
        }
