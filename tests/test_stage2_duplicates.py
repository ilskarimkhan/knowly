"""A suggestion is account scoped and never changes either task."""

import json
import unittest
from uuid import uuid4

from fastapi import HTTPException

from app.agent import apply_proposal, proposal_view
from app.db import db, revision
from app.duplicates import suggestions
from app.models import Task
from app.service import add_task
from tests import test_stage1_privacy as privacy_fixture


class DuplicateSuggestions(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = privacy_fixture.Stage1Privacy.asyncSetUp
    asyncTearDown = privacy_fixture.Stage1Privacy.asyncTearDown
    make_document = privacy_fixture.Stage1Privacy.make_document

    def proposal(self, actions):
        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    revision(c, self.user),
                    json.dumps(
                        {"actions": actions, "context_documents": [], "context_origins": []}
                    ),
                    "pending",
                ),
            )
        return ident

    @staticmethod
    def draft():
        return {
            "tool": "create_task",
            "task": {
                "title": "Квадратные уравнения",
                "duration_minutes": 30,
                "deadline": "2030-01-01T18:00:00Z",
            },
        }

    async def test_common_apply_rejects_duplicate_without_explicit_review(self):
        with db(write=True) as c:
            add_task(c, self.user, Task(**self.draft()["task"]))
        ident = self.proposal([self.draft()])
        with self.assertRaises(HTTPException) as error:
            apply_proposal(self.user, ident)
        self.assertEqual(error.exception.detail, {"code": "DUPLICATE_REVIEW_REQUIRED"})
        with db() as c:
            view = proposal_view(c, self.user, ident)
        token = view["review_tokens"][0]
        with self.assertRaises(HTTPException):
            apply_proposal(self.user, ident, indices=[0], expected_version=0, review_token=token)
        with self.assertRaises(HTTPException):
            apply_proposal(
                self.user,
                ident,
                indices=[0],
                expected_version=0,
                review_token="0" * 64,
                acknowledge_duplicates=True,
            )
        result = apply_proposal(
            self.user,
            ident,
            indices=[0],
            expected_version=0,
            review_token=token,
            acknowledge_duplicates=True,
        )
        self.assertEqual(result["status"], "applied")
        self.assertEqual(apply_proposal(self.user, ident), result)

    async def test_same_proposal_duplicates_require_individual_review(self):
        second_draft = self.draft()
        second_draft["task"]["deadline"] = "2030-01-01T23:00:00+05:00"
        ident = self.proposal([self.draft(), second_draft])
        with db() as c:
            view = proposal_view(c, self.user, ident)
        self.assertEqual(
            [x["proposal_action_index"] for x in view["duplicate_suggestions"]], [1, 0]
        )
        with self.assertRaises(HTTPException) as error:
            apply_proposal(self.user, ident)
        self.assertEqual(error.exception.detail, {"code": "DUPLICATE_REVIEW_REQUIRED"})
        first = apply_proposal(
            self.user,
            ident,
            indices=[0],
            expected_version=0,
            review_token=view["review_tokens"][0],
            acknowledge_duplicates=True,
        )
        self.assertEqual(first["action_states"], ["applied", "pending"])
        with db() as c:
            view = proposal_view(c, self.user, ident)
        second = apply_proposal(
            self.user,
            ident,
            indices=[1],
            expected_version=view["version"],
            review_token=view["review_tokens"][1],
            acknowledge_duplicates=True,
        )
        self.assertEqual(second["status"], "applied")

    async def test_distinct_deadlines_are_not_rejected_as_same_proposal_duplicates(self):
        second = self.draft()
        second["task"]["deadline"] = "2030-01-02T18:00:00Z"
        ident = self.proposal([self.draft(), second])
        with db() as c:
            self.assertEqual(proposal_view(c, self.user, ident)["duplicate_suggestions"], [])
        self.assertEqual(len(apply_proposal(self.user, ident)["task_ids"]), 2)

    async def test_suggestions_are_owner_scoped_and_do_not_merge(self):
        value = Task(
            title="Решить квадратные уравнения",
            duration_minutes=30,
            deadline="2030-01-01T18:00:00Z",
        )
        with db(write=True) as c:
            own = add_task(c, self.user, value)
            foreign = add_task(c, self.other, value)
            result = suggestions(
                c, self.user, [{"tool": "create_task", "task": {"title": value.title}}]
            )
            self.assertEqual([item["task_id"] for item in result], [own])
            self.assertNotEqual(own, foreign)
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )

    async def test_revoked_source_is_not_suggested(self):
        from app.provenance import add_origins, document_origin

        value = Task(title="Теорема Пифагора", duration_minutes=30, deadline="2030-01-01T18:00:00Z")
        with db(write=True) as c:
            task = add_task(c, self.user, value)
            add_origins(c, self.user, "task", task, [document_origin(self.document)])
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
            )
            self.assertEqual(
                suggestions(
                    c, self.user, [{"tool": "create_task", "task": {"title": value.title}}]
                ),
                [],
            )
