"""Partial confirmation retains original evidence indices and account CAS."""

import hashlib
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi import HTTPException

from app.agent import apply_proposal, discard_proposal_action, edit_proposal, proposal_view
from app.db import db, revision
from app.models import Task
from app.provenance import document_origin
from app.service import add_task
from tests import test_stage1_privacy as fixtures


class PartialProposals(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.Stage1Privacy.asyncSetUp
    asyncTearDown = fixtures.Stage1Privacy.asyncTearDown
    make_document = fixtures.Stage1Privacy.make_document

    def proposal(self, *, incomplete=True, continuation=False):
        ident = str(uuid4())
        quotes = ["Алгебра: упражнения 1–5.", "Биология: глава 2.", "История: глава 3."]
        text = "\n".join(quotes)
        actions = [
            {
                "tool": "create_task",
                "task": {
                    "title": quote,
                    "duration_minutes": None if incomplete and index == 1 else 30,
                    "deadline": "2030-01-01T18:00:00Z",
                },
                "evidence": quote,
            }
            for index, quote in enumerate(quotes)
        ]
        envelope = {
            "document_id": self.document,
            "context_documents": [self.document],
            "context_origins": [document_origin(self.document)],
            "actions": actions,
            "corrections": {},
        }
        if continuation:
            envelope["continuation"] = {
                "digest": hashlib.sha256(text.encode()).hexdigest(),
                "start": 0,
                "end": len(text),
                "evidence_offsets": [text.index(quote) for quote in quotes],
            }
        with db(write=True) as c:
            c.execute(
                "UPDATE documents SET text=? WHERE id=? AND user_id=?",
                (text, self.document, self.user),
            )
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (ident, self.user, revision(c, self.user), json.dumps(envelope), "pending"),
            )
            c.execute(
                "INSERT INTO proposal_details(proposal_id,user_id,version) VALUES(?,?,0)",
                (ident, self.user),
            )
        return ident, envelope

    def count(self):
        with db() as c:
            return c.execute(
                "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
            ).fetchone()["n"]

    async def test_two_ready_actions_apply_then_remaining_is_corrected_and_applied(self):
        proposal, _ = self.proposal()
        first = apply_proposal(self.user, proposal, indices=[0, 2], expected_version=0)
        self.assertEqual(first["status"], "pending")
        self.assertEqual(first["action_states"], ["applied", "pending", "applied"])
        self.assertEqual(first["pending_indices"], [1])
        self.assertEqual(self.count(), 2)
        with db(write=True) as c:
            view = proposal_view(c, self.user, proposal)
            self.assertEqual(
                view["remaining_issues"], [{"index": 1, "issues": ["duration_minutes"]}]
            )
            self.assertEqual(view["issues"], [[], ["duration_minutes"], []])
            edited = edit_proposal(
                c, self.user, proposal, 1, first["version"], {"duration_minutes": 25}
            )
        second = apply_proposal(
            self.user, proposal, indices=[1], expected_version=edited["version"]
        )
        self.assertEqual(second["status"], "applied")
        self.assertEqual(len(second["task_ids"]), 3)
        self.assertEqual(self.count(), 3)
        self.assertEqual(apply_proposal(self.user, proposal)["task_ids"], second["task_ids"])

    async def test_subset_repeat_is_idempotent_and_cannot_rebase_other_changes(self):
        proposal, _ = self.proposal()
        first = apply_proposal(self.user, proposal, indices=[0], expected_version=0)
        with db(write=True) as c:
            add_task(
                c,
                self.user,
                Task(title="External", duration_minutes=15, deadline="2030-01-01T18:00:00Z"),
            )
        repeated = apply_proposal(self.user, proposal, indices=[0], expected_version=0)
        self.assertEqual(repeated["task_ids"], first["task_ids"])
        self.assertEqual(repeated["version"], first["version"])
        with self.assertRaises(HTTPException) as caught:
            apply_proposal(self.user, proposal, indices=[2], expected_version=first["version"])
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.count(), 2)

    async def test_default_apply_still_blocks_incomplete_siblings(self):
        proposal, _ = self.proposal()
        with self.assertRaises(HTTPException) as caught:
            apply_proposal(self.user, proposal)
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(self.count(), 0)

    async def test_original_continuation_offsets_survive_selected_nonfirst_index(self):
        proposal, envelope = self.proposal(continuation=True)
        result = apply_proposal(self.user, proposal, indices=[2], expected_version=0)
        with db() as c:
            evidence = c.execute(
                "SELECT quote,locator FROM task_evidence WHERE task_id=? AND user_id=?",
                (result["task_ids"][0], self.user),
            ).fetchone()
        self.assertEqual(evidence["quote"], envelope["actions"][2]["evidence"])
        self.assertEqual(
            evidence["locator"],
            f"Текст, символ {envelope['continuation']['evidence_offsets'][2] + 1}",
        )

    async def test_partial_apply_rechecks_revoke_and_foreign_owner(self):
        proposal, _ = self.proposal()
        with self.assertRaises(HTTPException) as foreign:
            apply_proposal(self.other, proposal, indices=[0], expected_version=0)
        self.assertEqual(foreign.exception.status_code, 404)
        first = apply_proposal(self.user, proposal, indices=[0], expected_version=0)
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=? AND user_id=?",
                (self.document, self.user),
            )
        with self.assertRaises(HTTPException) as revoked:
            apply_proposal(self.user, proposal, indices=[2], expected_version=first["version"])
        self.assertEqual(revoked.exception.status_code, 403)
        self.assertEqual(self.count(), 1)

    async def test_invalid_selected_evidence_rolls_back_entire_subset(self):
        proposal, envelope = self.proposal()
        envelope["actions"][2]["evidence"] = "Not in document"
        with db(write=True) as c:
            c.execute(
                "UPDATE proposals SET actions=? WHERE id=? AND user_id=?",
                (json.dumps(envelope), proposal, self.user),
            )
        with self.assertRaises(HTTPException):
            apply_proposal(self.user, proposal, indices=[0, 2], expected_version=0)
        self.assertEqual(self.count(), 0)
        with db() as c:
            self.assertEqual(proposal_view(c, self.user, proposal)["version"], 0)

    async def test_discard_ready_and_incomplete_actions_never_creates_tasks(self):
        proposal, _ = self.proposal()
        for index in range(3):
            result = discard_proposal_action(self.user, proposal, index, index)
            repeated = discard_proposal_action(self.user, proposal, index, index)
            self.assertEqual(result, repeated)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["pending_indices"], [])
        self.assertEqual(self.count(), 0)
        with self.assertRaises(HTTPException):
            apply_proposal(self.user, proposal, indices=[0], expected_version=3)

    async def test_discard_after_revoke_does_not_disclose_content_or_rebase_plan(self):
        proposal, _ = self.proposal()
        first = apply_proposal(self.user, proposal, indices=[0], expected_version=0)
        with db(write=True) as c:
            add_task(
                c,
                self.user,
                Task(title="External", duration_minutes=15, deadline="2030-01-01T18:00:00Z"),
            )
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=? AND user_id=?",
                (self.document, self.user),
            )
            base = c.execute(
                "SELECT base_revision FROM proposals WHERE id=?", (proposal,)
            ).fetchone()["base_revision"]
        result = discard_proposal_action(self.user, proposal, 1, first["version"])
        self.assertNotIn("actions", result)
        with db() as c:
            self.assertEqual(
                c.execute("SELECT base_revision FROM proposals WHERE id=?", (proposal,)).fetchone()[
                    "base_revision"
                ],
                base,
            )

    async def test_applied_and_rejected_actions_are_not_editable(self):
        proposal, _ = self.proposal()
        first = apply_proposal(self.user, proposal, indices=[0], expected_version=0)
        result = discard_proposal_action(self.user, proposal, 1, first["version"])
        for index in (0, 1):
            with self.assertRaises(HTTPException) as caught, db(write=True) as c:
                edit_proposal(
                    c, self.user, proposal, index, result["version"], {"title": "Overwrite"}
                )
            self.assertEqual(caught.exception.status_code, 409)

    async def test_validation_and_stale_versions_do_not_write(self):
        proposal, _ = self.proposal()
        for indices, version in (([], 0), ([True], 0), ([8], 0), ([0, 0], 0), ([0], None)):
            with self.assertRaises(HTTPException) as caught:
                apply_proposal(self.user, proposal, indices=indices, expected_version=version)
            self.assertEqual(caught.exception.status_code, 422)
        with self.assertRaises(HTTPException) as caught:
            apply_proposal(self.user, proposal, indices=[0], expected_version=1)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.count(), 0)

    async def test_concurrent_selected_decisions_only_one_version_wins(self):
        proposal, _ = self.proposal(incomplete=False)

        def apply(index):
            try:
                return apply_proposal(self.user, proposal, indices=[index], expected_version=0)[
                    "status"
                ]
            except HTTPException as error:
                return error.status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(apply, (0, 2)))
        self.assertCountEqual(outcomes, ["pending", 409])
        self.assertEqual(self.count(), 1)


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class PartialProposalsPostgreSQL(PartialProposals):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        cls.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()
