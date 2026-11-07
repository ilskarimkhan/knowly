"""Linked cards never persist source text and fail closed on revocation."""

import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.api_review import Review
from app.db import db
from app.learning import cards, delete_card, reveal, review
from app.learning_linked import LINKED_PROMPT, UNAVAILABLE, create, has_due, preview
from app.provenance import retire_origin
from app.telegram_review import screen_allowed
from tests import test_stage1_privacy as fixture
from tests import test_study_station as study_fixture


class LinkedStudyCards(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = study_fixture.StudyStation.asyncSetUp
    asyncTearDown = study_fixture.StudyStation.asyncTearDown
    make_document = study_fixture.StudyStation.make_document
    answer = study_fixture.StudyStation.answer

    def create_card(self, request="request-1", subject="Алгебра", topic="Сложение"):
        with db(write=True) as c:
            return create(c, self.user, self.task, self.resource, "q", subject, topic, request)

    async def test_creation_is_explicit_idempotent_and_keeps_no_source_copy(self):
        with db(read_only=True) as c:
            with self.assertRaises(HTTPException) as no_mistake:
                preview(c, self.user, self.task, self.resource, "q")
        self.assertEqual(no_mistake.exception.status_code, 409)
        self.answer(index=0)
        with db(read_only=True) as c:
            self.assertEqual(preview(c, self.user, self.task, self.resource, "q")["answer"], "4")
        result = self.create_card()
        ident = result["id"]
        with db(read_only=True) as c:
            stored = c.execute("SELECT * FROM learning_cards WHERE id=?", (ident,)).fetchone()
            self.assertEqual(stored["prompt"], LINKED_PROMPT)
            self.assertEqual(stored["answer"], UNAVAILABLE)
            self.assertNotIn("2+2?", str(dict(stored)))
        self.assertEqual(reveal(self.user, ident)["answer"], "4")
        self.assertEqual(cards(self.user)[0]["prompt"], "2+2?")
        self.assertTrue(self.create_card()["replayed"])
        with self.assertRaises(HTTPException) as mismatch:
            self.create_card(topic="Другая тема")
        self.assertEqual(mismatch.exception.status_code, 409)
        with self.assertRaises(HTTPException) as duplicate:
            self.create_card(request="another-request")
        self.assertEqual(duplicate.exception.status_code, 409)
        self.answer(index=1, request="corrected")
        self.assertTrue(self.create_card()["replayed"])
        with self.assertRaises(HTTPException):
            reveal(self.other, ident)

    async def test_revocation_hides_card_blocks_rating_and_queued_screen(self):
        from app.telegram_review import handle
        from app.telegram_ui import delivery_allowed

        self.answer(index=0)
        ident = self.create_card()["id"]
        with db(read_only=True) as c:
            self.assertTrue(screen_allowed(c, self.user, {"id": ident, "version": 1}))
            self.assertTrue(has_due(c, self.user, 9999999999))
            source = c.execute(
                "SELECT source_id FROM document_policy WHERE user_id=? AND document_id=?",
                (self.user, self.document),
            ).fetchone()["source_id"]
        screen = handle(self.user, f"la:1:{ident}", (source, "77"))
        self.assertIn("2+2?", screen[0])
        self.assertEqual(
            screen.study_resource, {"task_id": self.task, "resource_id": self.resource}
        )
        self.assertTrue(delivery_allowed(self.user, screen))
        fixture.Stage1Privacy.revoke(self)
        self.assertFalse(delivery_allowed(self.user, screen))
        from app.telegram_navigation import screen as navigation_screen

        fallback = navigation_screen(self.user, source, "77", f"la:1:{ident}")
        self.assertNotIn("2+2?", fallback[0])
        self.assertIn("недоступна", fallback[0])
        listed = cards(self.user)[0]
        self.assertTrue(listed["source_unavailable"])
        self.assertEqual(listed["prompt"], UNAVAILABLE)
        self.assertNotIn("answer", listed)
        for operation in (
            lambda: reveal(self.user, ident),
            lambda: self.create_card(),
            lambda: review(
                self.user, ident, Review(rating="good", expected_version=1, request_id="review")
            ),
        ):
            with self.assertRaises(HTTPException) as denied:
                operation()
            self.assertEqual(denied.exception.status_code, 403)
        with db(read_only=True) as c:
            self.assertFalse(screen_allowed(c, self.user, {"id": ident, "version": 1}))
            self.assertFalse(has_due(c, self.user, 9999999999))
        delete_card(self.user, ident, 1)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM learning_linked_cards WHERE card_id=?", (ident,)
                ).fetchone()
            )

    async def test_retired_or_missing_source_never_falls_back_to_stored_text(self):
        self.answer(index=0)
        ident = self.create_card()["id"]
        with db(write=True) as c:
            retire_origin(c, self.user, "resource", self.resource)
        self.assertTrue(cards(self.user)[0]["source_unavailable"])
        with self.assertRaises(HTTPException):
            reveal(self.user, ident)
        with db(write=True) as c:
            c.execute(
                "DELETE FROM learning_linked_cards WHERE user_id=? AND card_id=?",
                (self.user, ident),
            )
        with self.assertRaises(HTTPException):
            reveal(self.user, ident)

    async def test_corrupted_pack_is_unavailable_and_does_not_abort_queue(self):
        from app.learning_linked import scan_due

        self.answer(index=0)
        ident = self.create_card()["id"]
        with db(write=True) as c:
            c.execute(
                "UPDATE resources SET content='{}' WHERE user_id=? AND id=?",
                (self.user, self.resource),
            )
        self.assertTrue(cards(self.user)[0]["source_unavailable"])
        with db(read_only=True) as c:
            self.assertIsNone(scan_due(c, self.user, 9999999999)["card"])
            self.assertFalse(screen_allowed(c, self.user, {"id": ident, "version": 1}))

    async def test_queue_checks_a_revoked_shared_resource_only_once_per_page(self):
        from uuid import uuid4

        from app import learning_linked

        self.answer(index=0)
        first = self.create_card()["id"]
        with db(write=True) as c:
            topic = c.execute(
                "SELECT topic_id FROM learning_cards WHERE id=?", (first,)
            ).fetchone()["topic_id"]
            for number in range(49):
                ident = str(uuid4())
                c.execute(
                    "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                    (ident, self.user, topic, "mistake", LINKED_PROMPT, UNAVAILABLE, "", 1, 1),
                )
                c.execute(
                    "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                    (self.user, ident, self.task, self.resource, f"synthetic-{number}"),
                )
            # Revocation through the source is not an obvious document-policy
            # denial; all shared cards should still need only one full check.
            c.execute(
                "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=(SELECT source_id FROM document_policy WHERE user_id=? AND document_id=?)",
                (self.user, self.user, self.document),
            )
        with (
            patch("app.learning_linked.load", wraps=learning_linked.load) as load,
            db(read_only=True) as c,
        ):
            result = learning_linked.scan_due(c, self.user, 9999999999)
        self.assertIsNone(result["card"])
        self.assertEqual(load.call_count, 1)

    async def test_queue_rechecks_permissions_after_cached_selection(self):
        from app import learning_linked

        self.answer(index=0)
        self.create_card()
        original, calls = learning_linked.load, []

        def revoke_after_first_read(*args):
            calls.append(True)
            result = original(*args)
            if len(calls) == 1:
                fixture.Stage1Privacy.revoke(self)
            return result

        with (
            patch("app.learning_linked.load", side_effect=revoke_after_first_read),
            db(read_only=True) as c,
        ):
            result = learning_linked.scan_due(c, self.user, 9999999999)
        self.assertIsNone(result["card"])
        self.assertEqual(len(calls), 2)

    async def test_queue_skips_many_denied_sources_and_resumes_with_live_permission(self):
        from uuid import uuid4

        from app import learning_linked

        self.answer(index=0)
        available_id = self.create_card()["id"]
        denied_cards, denied_documents, unknown_cards = [], [], []
        with db(write=True) as c:
            topic = c.execute(
                "SELECT topic_id FROM learning_cards WHERE id=?", (available_id,)
            ).fetchone()["topic_id"]
            for number in range(51):
                task, resource, document, card = (str(uuid4()) for _ in range(4))
                denied_cards.append(card)
                denied_documents.append(document)
                c.execute(
                    "INSERT INTO tasks VALUES(?,?,NULL,?,30,?)",
                    (task, self.user, "Synthetic", "2030-01-01T00:00:00Z"),
                )
                c.execute(
                    "INSERT INTO resources VALUES(?,?,?,?)",
                    (resource, self.user, task, self.pack.model_dump_json()),
                )
                c.execute(
                    "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                    (document, self.user, "synthetic.txt", "txt", "", ""),
                )
                c.execute(
                    "INSERT INTO document_policy VALUES(?,?,0,NULL,NULL)", (self.user, document)
                )
                c.execute(
                    "INSERT INTO artifact_origins VALUES(?,?,?,?,?,?)",
                    (self.user, "resource", resource, "document", document, "agent"),
                )
                c.execute(
                    "INSERT INTO artifact_origins VALUES(?,?,?,?,?,?)",
                    (self.user, "task", task, "user", task, "source"),
                )
                c.execute(
                    "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                    (card, self.user, topic, "mistake", LINKED_PROMPT, UNAVAILABLE, "", 0, number),
                )
                c.execute(
                    "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                    (self.user, card, task, resource, learning_linked.question_hash("q")),
                )
            for number in range(51):
                card = str(uuid4())
                unknown_cards.append(card)
                c.execute(
                    "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                    (
                        card,
                        self.user,
                        topic,
                        "mistake",
                        LINKED_PROMPT,
                        UNAVAILABLE,
                        "",
                        0,
                        100 + number,
                    ),
                )
        with (
            patch("app.learning_linked.load", wraps=learning_linked.load) as load,
            db(read_only=True) as c,
        ):
            page = learning_linked.due_page(c, self.user, 9999999999)
            self.assertEqual([item["id"] for item in page["items"]], denied_cards[:5])
            self.assertTrue(all(item["source_unavailable"] for item in page["items"]))
            self.assertTrue(all("answer" not in item for item in page["items"]))
            first = learning_linked.scan_due(c, self.user, 9999999999)
            self.assertIsNone(first["card"])
            # Known denials are skipped quickly; unknown cards still consume
            # the normal bounded review budget and are never skipped by it.
            self.assertEqual(first["after"]["id"], unknown_cards[49])
            load.assert_not_called()
            after = first["after"]
            second = learning_linked.scan_due(
                c, self.user, 9999999999, (after["due_at"], after["id"])
            )
            self.assertEqual(second["card"]["id"], available_id)
            self.assertEqual(load.call_count, 2)
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=1 WHERE user_id=? AND document_id=?",
                (self.user, denied_documents[0]),
            )
        with db(read_only=True) as c:
            restored = learning_linked.scan_due(c, self.user, 9999999999)
            self.assertEqual(restored["card"]["id"], denied_cards[0])
            self.assertEqual(restored["card"]["prompt"], "2+2?")

    async def test_denial_prefilter_is_owner_scoped_and_does_not_grant_access(self):
        from app import learning_linked

        self.answer(index=0)
        ident = self.create_card()["id"]
        with db(write=True) as c:
            # A different account's origin must not hide this user's resource.
            c.execute(
                "INSERT INTO artifact_origins VALUES(?,?,?,?,?,?)",
                (self.other, "resource", self.resource, "unverified", "other", "source"),
            )
            retire_origin(c, self.other, "document", self.document)
        with db(read_only=True) as c:
            self.assertEqual(
                learning_linked.scan_due(c, self.user, 9999999999)["card"]["id"], ident
            )
        with db(write=True) as c:
            retire_origin(c, self.user, "document", self.document)
        with (
            patch("app.learning_linked.load", wraps=learning_linked.load) as load,
            db(read_only=True) as c,
        ):
            self.assertIsNone(learning_linked.scan_due(c, self.user, 9999999999)["card"])
            load.assert_not_called()
        with db(write=True) as c:
            c.execute(
                "DELETE FROM origin_tombstones WHERE user_id=? AND origin_kind='document' AND origin_id=?",
                (self.user, self.document),
            )
            c.execute(
                "INSERT INTO artifact_origins VALUES(?,?,?,?,?,?)",
                (self.user, "resource", self.resource, "unverified", "unknown", "source"),
            )
        with (
            patch("app.learning_linked.load", wraps=learning_linked.load) as load,
            db(read_only=True) as c,
        ):
            self.assertIsNone(learning_linked.scan_due(c, self.user, 9999999999)["card"])
            load.assert_not_called()
        with db(write=True) as c:
            c.execute(
                "DELETE FROM artifact_origins WHERE user_id=? AND artifact_kind='resource' AND artifact_id=? AND origin_kind='unverified'",
                (self.user, self.resource),
            )
            # The shortcut cannot see task-only provenance. Full checks must
            # still reject it before any source text is returned.
            c.execute(
                "INSERT INTO artifact_origins VALUES(?,?,?,?,?,?)",
                (self.user, "task", self.task, "unverified", "unknown", "source"),
            )
        with (
            patch("app.learning_linked.load", wraps=learning_linked.load) as load,
            db(read_only=True) as c,
        ):
            self.assertIsNone(learning_linked.scan_due(c, self.user, 9999999999)["card"])
            self.assertEqual(load.call_count, 1)

    async def test_failed_create_rolls_back_taxonomy_and_card(self):
        self.answer(index=0)
        with patch("app.learning_linked.preview", side_effect=HTTPException(403, "revoked")):
            with self.assertRaises(HTTPException):
                self.create_card()
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM learning_subjects WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM learning_cards WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_concurrent_retries_create_only_one_card(self):
        from concurrent.futures import ThreadPoolExecutor

        self.answer(index=0)
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: self.create_card(), range(4)))
        self.assertEqual(len({result["id"] for result in results}), 1)
        self.assertEqual(sum(not result["replayed"] for result in results), 1)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM learning_linked_cards WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )

    async def test_api_requires_confirmation_and_owner(self):
        import httpx

        from app.main import app

        self.answer(index=0)
        transport = httpx.ASGITransport(app=app, client=(self.user, 1))
        body = {
            "task_id": self.task,
            "expected_resource": self.resource,
            "question_id": "q",
            "subject": "Math",
            "topic": "Sums",
            "request_id": "linked-api",
            "confirm_creation": True,
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            denied = await client.post(
                "/api/learning/linked-cards",
                json={**body, "confirm_creation": False},
                headers={"Authorization": "Bearer " + self.user},
            )
            self.assertEqual(denied.status_code, 422)
            other = await client.post(
                "/api/learning/linked-cards",
                json=body,
                headers={"Authorization": "Bearer " + self.other},
            )
            self.assertEqual(other.status_code, 404)
            created = await client.post(
                "/api/learning/linked-cards",
                json=body,
                headers={"Authorization": "Bearer " + self.user},
            )
            self.assertEqual(created.status_code, 201, created.text)


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class LinkedStudyCardsPostgreSQL(LinkedStudyCards):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        cls.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()
