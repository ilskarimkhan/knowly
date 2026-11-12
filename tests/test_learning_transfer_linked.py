"""Optional linked-card and history transfers retain privacy and explicit consent."""

import unittest
from uuid import uuid4

from fastapi import HTTPException

from app.api_review import Review
from app.db import db
from app.learning import delete_card, history, reveal, review
from app.learning_export import export
from app.learning_import import apply, preview
from app.learning_linked import LINKED_PROMPT, UNAVAILABLE
from tests import test_learning_linked as fixture
from tests import test_stage1_privacy as privacy_fixture


class LinkedTransfer(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.LinkedStudyCards.asyncSetUp
    asyncTearDown = fixture.LinkedStudyCards.asyncTearDown
    make_document = fixture.LinkedStudyCards.make_document
    answer = fixture.LinkedStudyCards.answer
    create_card = fixture.LinkedStudyCards.create_card

    async def test_linked_card_and_history_fail_closed_and_recover_when_allowed(self):
        self.answer(index=0)
        card = self.create_card()["id"]
        review(self.user, card, Review(rating="good", expected_version=1, request_id="rating"))
        data = export(self.user)
        duplicate = preview(self.user, data, True, True)
        self.assertEqual(duplicate["linked_cards"], 0)
        self.assertEqual(duplicate["skipped_reviews"], 1)
        delete_card(self.user, card, 2)
        privacy_fixture.Stage1Privacy.revoke(self)
        denied = preview(self.user, data, True, True)
        self.assertEqual((denied["linked_cards"], denied["skipped_reviews"]), (0, 1))
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=1 WHERE user_id=? AND document_id=?",
                (self.user, self.document),
            )
        plan = preview(self.user, data, True, True)
        self.assertEqual((plan["linked_cards"], plan["imported_reviews"]), (1, 1))
        request = uuid4()
        with self.assertRaises(HTTPException) as mismatch:
            apply(self.user, data, plan["sha256"], plan["revision"], request, True, True, "0" * 64)
        self.assertEqual(mismatch.exception.status_code, 409)
        privacy_fixture.Stage1Privacy.revoke(self)
        with self.assertRaises(HTTPException) as revoked:
            apply(
                self.user,
                data,
                plan["sha256"],
                plan["revision"],
                request,
                True,
                True,
                plan["plan_hash"],
            )
        self.assertEqual(revoked.exception.status_code, 409)
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=1 WHERE user_id=? AND document_id=?",
                (self.user, self.document),
            )
        result = apply(
            self.user,
            data,
            plan["sha256"],
            plan["revision"],
            request,
            True,
            True,
            plan["plan_hash"],
        )
        self.assertEqual((result["imported_linked_cards"], result["imported_reviews"]), (1, 1))
        self.assertTrue(
            apply(
                self.user,
                data,
                plan["sha256"],
                plan["revision"],
                request,
                True,
                True,
                plan["plan_hash"],
            )["replayed"]
        )
        with db(read_only=True) as c:
            stored = c.execute(
                "SELECT * FROM learning_cards WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertEqual((stored["prompt"], stored["answer"]), (LINKED_PROMPT, UNAVAILABLE))
            self.assertNotIn("2+2?", str(dict(stored)))
            restored = stored["id"]
        privacy_fixture.Stage1Privacy.revoke(self)
        with self.assertRaises(HTTPException):
            reveal(self.user, restored)
        self.assertTrue(history(self.user, restored, 10)[0]["imported"])
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=1 WHERE user_id=? AND document_id=?",
                (self.user, self.document),
            )
        self.assertEqual(reveal(self.user, restored)["answer"], "4")

    async def test_other_account_cannot_import_foreign_reference(self):
        self.answer(index=0)
        self.create_card()
        data = export(self.user)
        plan = preview(self.other, data, True, False)
        result = apply(
            self.other,
            data,
            plan["sha256"],
            plan["revision"],
            uuid4(),
            True,
            False,
            plan["plan_hash"],
        )
        self.assertEqual(result["imported_linked_cards"], 0)
        self.assertEqual(result["skipped_linked_cards"], 1)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM learning_cards WHERE user_id=?", (self.other,)).fetchone()
            )

    async def test_link_without_wrong_attempt_cannot_unlock_answer(self):
        self.answer(index=0)
        card = self.create_card()["id"]
        data = export(self.user)
        delete_card(self.user, card, 1)
        with db(write=True) as c:
            c.execute(
                "DELETE FROM attempts WHERE user_id=? AND resource_id=?", (self.user, self.resource)
            )
        plan = preview(self.user, data, True, False)
        self.assertEqual((plan["linked_cards"], plan["skipped_linked_cards"]), (0, 1))

    async def test_forged_question_hash_cannot_unlock_an_unanswered_question(self):
        import json
        from hashlib import sha256

        self.answer(index=0)
        card = self.create_card()["id"]
        with db(write=True) as c:
            content = json.loads(
                c.execute(
                    "SELECT content FROM resources WHERE user_id=? AND id=?",
                    (self.user, self.resource),
                ).fetchone()["content"]
            )
            content["drills"].append(
                {
                    "id": "unanswered",
                    "question": "Secret?",
                    "options": ["A", "B"],
                    "answer_index": 1,
                    "explanation": "B",
                }
            )
            c.execute(
                "UPDATE resources SET content=? WHERE user_id=? AND id=?",
                (json.dumps(content), self.user, self.resource),
            )
        bundle = json.loads(export(self.user))
        bundle["cards"][0]["source_reference"]["question_hash"] = sha256(b"unanswered").hexdigest()
        delete_card(self.user, card, 1)
        plan = preview(self.user, json.dumps(bundle).encode(), True, False)
        self.assertEqual((plan["linked_cards"], plan["skipped_linked_cards"]), (0, 1))
