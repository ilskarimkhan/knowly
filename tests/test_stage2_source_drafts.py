"""Source extraction drafts preserve unknown values and permissions."""

import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.agent import apply_proposal, edit_proposal, proposal_view
from app.db import db
from app.models import Extraction
from app.provenance import add_origins, document_origin
from app.service import extract_message


class SourceDrafts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": getattr(self, "postgres_url", ""),
                "KNOWLY_NODE_ROLE": "server" if getattr(self, "postgres_url", "") else "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
            },
            clear=True,
        )
        self.env.start()
        self.user, self.other, self.source, self.message, self.document = [
            str(uuid4()) for _ in range(5)
        ]
        self.text = "Решить квадратные уравнения к пятнице. Время выполнения не указано."
        with db(write=True) as c:
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source, self.user, "telegram", '["course"]'),
            )
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (self.source, self.user, "[]"))
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (self.message, self.user, self.source, "1", self.text),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    self.message,
                    self.user,
                    "course",
                    "teacher-message",
                    "2026-10-27T10:00:00+00:00",
                    "source",
                ),
            )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (self.document, self.user, "source.txt", "txt", "{}", self.text),
            )
            c.execute(
                "INSERT INTO document_policy VALUES(?,?,1,?,?)",
                (self.user, self.document, self.source, "course"),
            )
            add_origins(
                c, self.user, "message", self.message, [document_origin(self.document, "source")]
            )

    async def asyncTearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def result(self, **overrides):
        candidate = {
            "title": "Решить квадратные уравнения",
            "deadline": "2026-10-30T13:00:00Z",
            "duration_minutes": None,
            "confidence": 0.9,
            "evidence": self.text,
        }
        candidate.update(overrides)
        return Extraction(tasks=[candidate], needs_clarification=True)

    async def extract(self, result=None):
        model = AsyncMock(return_value=result or self.result())
        with patch("app.service.ai.generate", model):
            value = await extract_message(self.user, self.message, "groq")
        return value, model

    async def test_nullable_fields_become_owner_scoped_reviewable_proposal(self):
        result, _ = await self.extract()
        self.assertEqual(result["status"], "needs_clarification")
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
            row = c.execute(
                "SELECT * FROM proposals WHERE id=?", (result["proposal_id"],)
            ).fetchone()
            data = json.loads(row["actions"])
            self.assertEqual(data["source_message_id"], self.message)
            self.assertEqual(
                data["source_text_sha256"], hashlib.sha256(self.text.encode()).hexdigest()
            )
            self.assertIsNone(data["actions"][0]["task"]["duration_minutes"])
            self.assertEqual(data["actions"][0]["evidence"], self.text)
            self.assertEqual(data["actions"][0]["uncertain_fields"], ["duration_minutes"])
            self.assertEqual(data["source_values"]["deadline"], "2026-10-30T13:00:00Z")
            self.assertEqual(
                proposal_view(c, self.user, result["proposal_id"])["issues"], [["duration_minutes"]]
            )
            with self.assertRaises(HTTPException) as error:
                proposal_view(c, self.other, result["proposal_id"])
            self.assertEqual(error.exception.status_code, 404)

    async def test_retry_is_idempotent_and_does_not_repeat_ai(self):
        first, model = await self.extract()
        model.reset_mock()
        with patch("app.service.ai.generate", model):
            second = await extract_message(self.user, self.message)
        self.assertEqual(first["proposal_id"], second["proposal_id"])
        model.assert_not_awaited()
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM proposals WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )

    async def test_unknown_deadline_and_unspecified_clarification_never_autoschedule(self):
        value, _ = await self.extract(self.result(deadline=None, duration_minutes=30))
        with db() as c:
            draft = proposal_view(c, self.user, value["proposal_id"])
            self.assertEqual(draft["issues"], [["deadline"]])

    async def test_partial_and_conflicting_deadline_spans_remain_exact_and_unresolved(self):
        self.text = "Алгебра: сдать в понедельник или во вторник. Длительность не указана."
        with db(write=True) as c:
            c.execute(
                "UPDATE messages SET text=? WHERE user_id=? AND id=?",
                (self.text, self.user, self.message),
            )
        value, _ = await self.extract(
            self.result(
                deadline=None,
                duration_minutes=None,
                uncertain_fields=["deadline"],
                deadline_spans=["понедельник", "вторник"],
            )
        )
        with db() as c:
            row = c.execute(
                "SELECT actions FROM proposals WHERE user_id=? AND id=?",
                (self.user, value["proposal_id"]),
            ).fetchone()
            envelope = json.loads(row["actions"])
            self.assertEqual(envelope["deadline_spans"], ["понедельник", "вторник"])
            self.assertIsNone(envelope["source_values"]["deadline"])
            self.assertEqual(
                proposal_view(c, self.user, value["proposal_id"])["issues"],
                [["deadline", "duration_minutes"]],
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_date_span_must_be_a_verbatim_substring_of_evidence(self):
        candidate = self.result(evidence="Решить квадратные уравнения", deadline_spans=["пятнице"])
        # The proposed span appears elsewhere in the message, but not in the
        # evidence quoted for this candidate: it must still be rejected.
        with (
            patch("app.service.ai.generate", AsyncMock(return_value=candidate)),
            self.assertRaises(HTTPException) as error,
        ):
            await extract_message(self.user, self.message)
        self.assertEqual(error.exception.status_code, 502)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM proposals WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_absent_deadline_spans_are_backward_compatible(self):
        candidate = self.result()
        self.assertEqual(candidate.tasks[0].deadline_spans, [])
        value, _ = await self.extract(candidate)
        with db() as c:
            envelope = json.loads(
                c.execute(
                    "SELECT actions FROM proposals WHERE user_id=? AND id=?",
                    (self.user, value["proposal_id"]),
                ).fetchone()["actions"]
            )
            self.assertEqual(envelope["deadline_spans"], [])

    async def test_unspecified_ambiguity_requires_both_fields_review(self):
        value, _ = await self.extract(self.result(duration_minutes=30))
        with db() as c:
            self.assertEqual(
                proposal_view(c, self.user, value["proposal_id"])["issues"],
                [["deadline", "duration_minutes"]],
            )

    async def test_complete_candidate_remains_needs_review_task(self):
        from app.source_evidence import read

        result = self.result(duration_minutes=30).model_copy(update={"needs_clarification": False})
        value, _ = await self.extract(result)
        self.assertEqual(value["status"], "needs_review")
        with db() as c:
            row = c.execute(
                "SELECT t.message_id,d.status FROM tasks t JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.id=?",
                (value["task_id"],),
            ).fetchone()
            self.assertEqual(row["message_id"], self.message)
            self.assertEqual(row["status"], "needs_review")
            evidence = read(c, self.user, value["task_id"])
            self.assertEqual(evidence["quote"], self.text)
            self.assertEqual(evidence["source_id"], self.source)
            self.assertEqual(evidence["corrected_fields"], [])
            self.assertIsNone(read(c, self.other, value["task_id"]))

    async def test_source_evidence_rejects_mismatched_owner_and_quote(self):
        from app.source_evidence import save

        result = self.result(duration_minutes=30).model_copy(update={"needs_clarification": False})
        value, _ = await self.extract(result)
        with db(write=True) as c:
            for user, message_id, quote in (
                (self.other, self.message, self.text),
                (self.user, str(uuid4()), self.text),
                (self.user, self.message, "not in the message"),
            ):
                with self.assertRaises(HTTPException):
                    save(c, user, value["task_id"], message_id, quote)

    async def test_invalid_evidence_or_model_supplied_message_id_never_persist(self):
        for candidate in (
            self.result(evidence="Not in source"),
            self.result(message_id=str(uuid4())),
        ):
            with (
                patch("app.service.ai.generate", AsyncMock(return_value=candidate)),
                self.assertRaises(HTTPException),
            ):
                await extract_message(self.user, self.message)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM proposals WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_revoke_or_message_change_during_inference_discards_result(self):
        async def revoke(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
                )
            return self.result()

        with patch("app.service.ai.generate", side_effect=revoke):
            self.assertEqual(
                await extract_message(self.user, self.message), {"status": "discarded"}
            )
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=1 WHERE document_id=?", (self.document,)
            )

        async def change(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE messages SET text='changed' WHERE id=? AND user_id=?",
                    (self.message, self.user),
                )
            return self.result()

        with patch("app.service.ai.generate", side_effect=change):
            self.assertEqual(
                await extract_message(self.user, self.message), {"status": "discarded"}
            )
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM proposals WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_incomplete_apply_rejected_then_user_correction_confirms_once(self):
        from app.source_evidence import read

        value, _ = await self.extract()
        proposal = value["proposal_id"]
        with self.assertRaises(HTTPException) as error:
            apply_proposal(self.user, proposal)
        self.assertEqual(error.exception.status_code, 422)
        with db(write=True) as c:
            edit_proposal(c, self.user, proposal, 0, 0, {"duration_minutes": 30})
        result = apply_proposal(self.user, proposal)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(apply_proposal(self.user, proposal)["task_ids"], result["task_ids"])
        with db() as c:
            row = c.execute(
                "SELECT message_id,minutes FROM tasks WHERE user_id=? AND id=?",
                (self.user, result["task_ids"][0]),
            ).fetchone()
            self.assertEqual((row["message_id"], row["minutes"]), (self.message, 30))
            envelope = json.loads(
                c.execute(
                    "SELECT actions FROM proposals WHERE user_id=? AND id=?", (self.user, proposal)
                ).fetchone()["actions"]
            )
            self.assertEqual(envelope["corrections"]["0"], ["duration_minutes"])
            self.assertIsNone(envelope["source_values"]["duration_minutes"])
            evidence = read(c, self.user, result["task_ids"][0])
            self.assertEqual(evidence["quote"], self.text)
            self.assertEqual(evidence["corrected_fields"], ["duration_minutes"])
            self.assertEqual(evidence["proposal_id"], proposal)

    async def test_revocation_and_changed_source_reject_pending_confirmation(self):
        value, _ = await self.extract()
        proposal = value["proposal_id"]
        with db(write=True) as c:
            edit_proposal(c, self.user, proposal, 0, 0, {"duration_minutes": 30})
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
            )
        with self.assertRaises(HTTPException) as error:
            apply_proposal(self.user, proposal)
        self.assertEqual(error.exception.status_code, 403)
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=1 WHERE document_id=?", (self.document,)
            )
            c.execute(
                "UPDATE messages SET text=? WHERE id=? AND user_id=?",
                (self.text + " changed", self.message, self.user),
            )
        with self.assertRaises(HTTPException) as error:
            apply_proposal(self.user, proposal)
        self.assertEqual(error.exception.status_code, 409)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_newer_teacher_revision_blocks_old_draft(self):
        value, _ = await self.extract()
        proposal = value["proposal_id"]
        newer = str(uuid4())
        with db(write=True) as c:
            edit_proposal(c, self.user, proposal, 0, 0, {"duration_minutes": 30})
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (newer, self.user, self.source, "2", "Новое содержание"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    newer,
                    self.user,
                    "course",
                    "teacher-message",
                    "2026-10-27T10:00:00+00:00",
                    "source",
                ),
            )
        with self.assertRaises(HTTPException) as error:
            apply_proposal(self.user, proposal)
        self.assertEqual(error.exception.status_code, 409)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class SourceDraftsPostgreSQL(SourceDrafts):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        cls.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()
