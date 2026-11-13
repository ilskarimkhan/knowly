"""Task actions have bounded undo and cannot overwrite newer changes."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi import HTTPException

from app.db import changed, db, revision
from app.models import Task
from app.service import add_task
from app.task_actions import latest, perform, undo
from app.task_actions_schema import SCHEMA
from app.tasks import view
from tests import test_stage1_privacy as fixture


class TaskActions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixture.Stage1Privacy.asyncSetUp(self)
        with db(write=True) as c:
            if not c.postgres:
                c.executescript(SCHEMA)
            self.task = add_task(
                c,
                self.user,
                Task(title="Keep title", duration_minutes=30, deadline="2030-01-10T18:00:00Z"),
            )

    asyncTearDown = fixture.Stage1Privacy.asyncTearDown
    make_document = fixture.Stage1Privacy.make_document

    def act(self, kind, start=None, request=None, expected=None, binding=None):
        with db(write=True) as c:
            return perform(
                c,
                self.user,
                self.task,
                kind,
                revision(c, self.user) if expected is None else expected,
                request or str(uuid4()),
                start,
                binding,
            )

    def revert(self, action, expected=None, user=None):
        with db(write=True) as c:
            owner = user or self.user
            return undo(
                c, owner, action["action_id"], revision(c, owner) if expected is None else expected
            )

    def snapshot(self):
        with db() as c:
            return view(c, self.user, self.task)

    async def test_postpone_then_undo_does_not_change_hard_deadline_or_metadata(self):
        with db() as c:
            before_origins = [
                dict(row)
                for row in c.execute(
                    "SELECT * FROM artifact_origins WHERE user_id=? AND artifact_id=?",
                    (self.user, self.task),
                ).fetchall()
            ]
        before = self.snapshot()
        action = self.act("postpone", "2030-01-09T10:00:00+05:00")
        self.assertTrue(action["undo_available"])
        self.assertEqual(self.snapshot()["not_before"], "2030-01-09T05:00:00+00:00")
        result = self.revert(action)
        self.assertEqual(result["status"], "undone")
        after = self.snapshot()
        for key in ("title", "deadline", "subject", "minutes", "status", "not_before"):
            self.assertEqual(after[key], before[key])
        with db() as c:
            self.assertEqual(
                [
                    dict(row)
                    for row in c.execute(
                        "SELECT * FROM artifact_origins WHERE user_id=? AND artifact_id=?",
                        (self.user, self.task),
                    ).fetchall()
                ],
                before_origins,
            )

    async def test_clear_postponement_is_idempotent_and_can_be_undone(self):
        self.act("postpone", "2030-01-09T10:00:00+05:00")
        postponed = self.snapshot()
        request = str(uuid4())
        expected = postponed["revision"]
        cleared = self.act("clear_postpone", request=request, expected=expected)
        self.assertTrue(cleared["undo_available"])
        self.assertIsNone(self.snapshot()["not_before"])
        self.assertEqual(self.snapshot()["deadline"], postponed["deadline"])
        replay = self.act("clear_postpone", request=request, expected=expected)
        self.assertEqual(replay["action_id"], cleared["action_id"])
        self.revert(cleared)
        self.assertEqual(self.snapshot()["not_before"], postponed["not_before"])

    async def test_clear_postponement_rejects_unscheduled_and_noop_has_no_undo(self):
        empty = self.act("clear_postpone")
        self.assertFalse(empty["undo_available"])
        self.act("complete")
        with self.assertRaises(HTTPException) as error:
            self.act("clear_postpone")
        self.assertEqual(error.exception.status_code, 409)

    async def test_complete_restore_and_only_latest_can_undo(self):
        complete = self.act("complete")
        self.assertEqual(self.snapshot()["status"], "completed")
        restore = self.act("restore")
        self.assertEqual(self.snapshot()["status"], "scheduled")
        with self.assertRaises(HTTPException) as caught:
            self.revert(complete)
        self.assertEqual(caught.exception.status_code, 409)
        self.revert(restore)
        self.assertEqual(self.snapshot()["status"], "completed")

    async def test_request_replay_and_undo_replay_are_idempotent(self):
        with db() as c:
            base = revision(c, self.user)
        first = self.act("complete", request="same", expected=base)
        self.assertEqual(self.act("complete", request="same", expected=base), first)
        result = self.revert(first)
        rev = self.snapshot()["revision"]
        self.assertEqual(self.revert(first)["status"], "undone")
        self.assertEqual(self.snapshot()["revision"], rev)
        self.assertEqual(result["revision"], rev)

    async def test_request_id_reuse_for_different_input_rejected(self):
        with db() as c:
            base = revision(c, self.user)
        self.act("complete", request="same", expected=base)
        with self.assertRaises(HTTPException) as caught:
            self.act("restore", request="same", expected=base)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_stale_action_and_intervening_write_block_undo(self):
        before = self.snapshot()
        action = self.act("complete")
        with self.assertRaises(HTTPException):
            self.act("restore", expected=before["revision"])
        with db(write=True) as c:
            changed(c, self.user, "timetable.updated")
        with self.assertRaises(HTTPException) as caught:
            self.revert(action)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.snapshot()["status"], "completed")

    async def test_unversioned_content_change_is_detected_by_guard(self):
        action = self.act("complete")
        with db(write=True) as c:
            c.execute(
                "UPDATE tasks SET title=? WHERE user_id=? AND id=?",
                ("New content", self.user, self.task),
            )
        with self.assertRaises(HTTPException):
            self.revert(action)
        self.assertEqual(self.snapshot()["title"], "New content")
        with db() as c:
            self.assertFalse(latest(c, self.user)["undo_available"])

    async def test_invalid_start_and_review_status_do_not_mutate(self):
        for value in (
            None,
            "2030-01-09T10:00:00",
            "2020-01-01T10:00:00Z",
            "2030-01-10T18:00:00Z",
            "2030-01-10T17:55:00Z",
            "2030-01-11T10:00:00Z",
        ):
            with self.subTest(value=value), self.assertRaises(HTTPException):
                self.act("postpone", value)
        with db(write=True) as c:
            c.execute("UPDATE task_details SET status='needs_review' WHERE task_id=?", (self.task,))
        with self.assertRaises(HTTPException):
            self.act("complete")
        self.assertIsNone(self.snapshot()["not_before"])

    async def test_owner_binding_and_action_id_isolation(self):
        action = self.act("complete")
        with self.assertRaises(HTTPException) as caught:
            self.revert(action, user=self.other)
        self.assertEqual(caught.exception.status_code, 404)
        with db(write=True) as c:
            with self.assertRaises(HTTPException) as caught:
                perform(c, self.other, self.task, "restore", revision(c, self.other), "foreign")
        self.assertEqual(caught.exception.status_code, 404)
        with db() as c:
            source = c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=?", (self.document,)
            ).fetchone()["source_id"]
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (source,))
        with self.assertRaises(HTTPException) as caught:
            self.act("restore", binding=(source, "77"))
        self.assertEqual(caught.exception.status_code, 403)

    async def test_undo_completion_rechecks_teacher_revision(self):
        with db(write=True) as c:
            source = c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=?", (self.document,)
            ).fetchone()["source_id"]
            old, new = str(uuid4()), str(uuid4())
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)", (old, self.user, source, "1", "Old")
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (old, self.user, "77", "external", "2030-01-01T10:00:00Z", "source"),
            )
            c.execute(
                "UPDATE tasks SET message_id=? WHERE id=? AND user_id=?",
                (old, self.task, self.user),
            )
        action = self.act("complete")
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)", (new, self.user, source, "2", "New")
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (new, self.user, "77", "external", "2030-01-01T10:00:00Z", "source"),
            )
        with self.assertRaises(HTTPException) as caught:
            self.revert(action)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_noop_does_not_create_a_new_undo_target(self):
        complete = self.act("complete")
        noop = self.act("complete")
        self.assertFalse(noop["undo_available"])
        with db() as c:
            self.assertEqual(latest(c, self.user)["action_id"], complete["action_id"])
        self.revert(complete)

    async def test_concurrent_same_revision_only_one_action_wins(self):
        base = self.snapshot()["revision"]

        def submit(kind):
            try:
                return self.act(
                    kind, "2030-01-09T10:00:00Z" if kind == "postpone" else None, expected=base
                )["status"]
            except HTTPException as error:
                return error.status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit, ("postpone", "complete")))
        self.assertCountEqual(results, ["applied", 409])

    async def test_source_restore_never_silently_cancels_peer_task(self):
        with db(write=True) as c:
            source = c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=?", (self.document,)
            ).fetchone()["source_id"]
            old, new = str(uuid4()), str(uuid4())
            for ident, event in ((old, "1"), (new, "2")):
                c.execute(
                    "INSERT INTO messages VALUES(?,?,?,?,?)",
                    (ident, self.user, source, event, event),
                )
                c.execute(
                    "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                    (ident, self.user, "77", "external", "2030-01-01T10:00:00Z", "source"),
                )
            peer = add_task(
                c,
                self.user,
                Task(
                    title="Peer",
                    duration_minutes=30,
                    deadline="2030-01-10T18:00:00Z",
                    message_id=old,
                ),
                "needs_review",
            )
            c.execute(
                "UPDATE tasks SET message_id=? WHERE id=? AND user_id=?",
                (new, self.task, self.user),
            )
        complete = self.act("complete")
        with self.assertRaises(HTTPException) as caught:
            self.revert(complete)
        self.assertEqual(caught.exception.status_code, 409)
        with db() as c:
            self.assertEqual(view(c, self.user, peer)["status"], "needs_review")
        self.assertEqual(self.snapshot()["status"], "completed")


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class TaskActionsPostgreSQL(TaskActions):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        cls.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()
