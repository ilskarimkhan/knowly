"""Source extraction drafts preserve unknown values and permissions.

Note: Golden fixtures in this test suite are developer regression benchmarks and
do not constitute independent human evaluations.
"""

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
from app.models import ExtractedEdit, ExtractedTask, Extraction, Task
from app.provenance import add_origins, document_origin
from app.service import add_task, extract_message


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
        self.text = "Решить квадратные уравнения к пятнице. Время выполнения 30 минут."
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

    async def test_invented_duration_requires_review_even_if_model_claims_certainty(self):
        self.text = "Решить квадратные уравнения к пятнице. Время выполнения не указано."
        with db(write=True) as c:
            c.execute("UPDATE messages SET text=? WHERE id=?", (self.text, self.message))
            c.execute("UPDATE documents SET text=? WHERE id=?", (self.text, self.document))
        prediction = self.result(duration_minutes=30).model_copy(
            update={"needs_clarification": False}
        )
        result, _ = await self.extract(prediction)
        self.assertEqual(result["status"], "needs_clarification")
        with db() as c:
            self.assertEqual(
                proposal_view(c, self.user, result["proposal_id"])["issues"], [["duration_minutes"]]
            )
            self.assertIsNone(
                proposal_view(c, self.user, result["proposal_id"])["actions"][0]["task"][
                    "duration_minutes"
                ]
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
        with self.assertRaises(HTTPException) as error:
            apply_proposal(self.user, result["proposal_id"])
        self.assertEqual(error.exception.status_code, 422)

    async def test_missing_cues_require_correction_before_source_task_is_applied(self):
        self.text = "Решить квадратные уравнения."
        with db(write=True) as c:
            c.execute("UPDATE messages SET text=? WHERE id=?", (self.text, self.message))
        prediction = self.result(duration_minutes=30).model_copy(
            update={"needs_clarification": False}
        )
        result, _ = await self.extract(prediction)
        proposal = result["proposal_id"]
        with db(write=True) as c:
            draft = proposal_view(c, self.user, proposal)
            self.assertEqual(draft["issues"], [["deadline", "duration_minutes"]])
            self.assertIsNone(draft["actions"][0]["task"]["deadline"])
            self.assertIsNone(draft["actions"][0]["task"]["duration_minutes"])
        with self.assertRaises(HTTPException):
            apply_proposal(self.user, proposal)
        with db(write=True) as c:
            edit_proposal(
                c,
                self.user,
                proposal,
                0,
                draft["version"],
                {"deadline": "2030-11-15T12:00:00Z", "duration_minutes": 30},
            )
        self.assertEqual(apply_proposal(self.user, proposal)["status"], "applied")

    async def test_teacher_duration_conflict_requires_manual_correction(self):
        task, _ = self.context_task()
        self.text = "На выполнение задания выделено 40 минут."
        with db(write=True) as c:
            c.execute("UPDATE messages SET text=? WHERE id=?", (self.text, self.message))
        edit = ExtractedEdit(
            action="update_task", task_id=task, duration_minutes=30, evidence=self.text
        )
        result, _ = await self.extract(Extraction(edits=[edit]))
        proposal = result["proposal_id"]
        with db(write=True) as c:
            draft = proposal_view(c, self.user, proposal)
            self.assertEqual(draft["issues"], [["duration_minutes"]])
            self.assertIsNone(draft["actions"][0]["duration_minutes"])
        with self.assertRaises(HTTPException):
            apply_proposal(self.user, proposal)
        with db(write=True) as c:
            edit_proposal(c, self.user, proposal, 0, draft["version"], {"duration_minutes": 40})
        self.assertEqual(apply_proposal(self.user, proposal)["status"], "applied")

    async def test_cancellation_does_not_require_an_unrelated_missing_deadline(self):
        task, _ = self.context_task()
        self.text = "Задание отменено. Срок не указан."
        with db(write=True) as c:
            c.execute("UPDATE messages SET text=? WHERE id=?", (self.text, self.message))
        edit = ExtractedEdit(action="cancel_task", task_id=task, evidence=self.text)
        result, _ = await self.extract(Extraction(edits=[edit]))
        with db(read_only=True) as c:
            self.assertEqual(proposal_view(c, self.user, result["proposal_id"])["issues"], [[]])
        self.assertEqual(apply_proposal(self.user, result["proposal_id"])["status"], "applied")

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

    async def test_source_evidence_cannot_be_read_after_source_revoked(self):
        from app.source_evidence import read

        result = self.result(duration_minutes=30).model_copy(update={"needs_clarification": False})
        value, _ = await self.extract(result)
        with db() as c:
            self.assertEqual(read(c, self.user, value["task_id"])["quote"], self.text)
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.source,))
        with db() as c, self.assertRaises(HTTPException) as error:
            read(c, self.user, value["task_id"])
        self.assertEqual(error.exception.status_code, 403)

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

    async def test_multiple_assignments_single_message_creates_reviewable_proposal(self):
        msg_id = str(uuid4())
        text = "Задания на неделю: Физика параграф 12 к 2026-11-01 12:00:00+00:00, 45 минут. Химия задачи 3-5 к 2026-11-02 15:00:00+00:00, 60 минут."
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (msg_id, self.user, self.source, "2", text),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    msg_id,
                    self.user,
                    "course",
                    "teacher-message",
                    "2026-10-27T10:00:00+00:00",
                    "source",
                ),
            )
            add_origins(c, self.user, "message", msg_id, [document_origin(self.document, "source")])
        result_model = Extraction(
            tasks=[
                ExtractedTask(
                    title="Физика: параграф 12",
                    deadline="2026-11-01T12:00:00Z",
                    duration_minutes=45,
                    confidence=0.9,
                    evidence="Физика параграф 12 к 2026-11-01 12:00:00+00:00, 45 минут",
                ),
                ExtractedTask(
                    title="Химия: задачи 3-5",
                    deadline="2026-11-02T15:00:00Z",
                    duration_minutes=60,
                    confidence=0.9,
                    evidence="Химия задачи 3-5 к 2026-11-02 15:00:00+00:00, 60 минут",
                ),
            ],
            needs_clarification=False,
        )
        model = AsyncMock(return_value=result_model)
        with patch("app.service.ai.generate", model):
            value = await extract_message(self.user, msg_id, "groq")
        self.assertEqual(value["status"], "needs_clarification")
        self.assertEqual(value["count"], 2)
        proposal_id = value["proposal_id"]
        # Ensure no tasks are auto-created in db
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
        # Apply the proposal
        apply_result = apply_proposal(self.user, proposal_id)
        self.assertEqual(apply_result["status"], "applied")
        with db() as c:
            tasks = c.execute(
                "SELECT title, deadline, minutes FROM tasks WHERE user_id=? ORDER BY deadline ASC",
                (self.user,),
            ).fetchall()
            self.assertEqual(len(tasks), 2)
            self.assertEqual(tasks[0]["title"], "Физика: параграф 12")
            self.assertEqual(tasks[1]["title"], "Химия: задачи 3-5")

    async def test_teacher_edit_deadline_shift_creates_reviewable_proposal(self):
        # 1. Existing task
        task_id = None
        with db(write=True) as c:
            task = Task(
                title="Математика: контрольная",
                deadline="2026-10-30T12:00:00Z",
                duration_minutes=45,
            )
            task_id = add_task(c, self.user, task, "scheduled")
        # 2. Teacher message with update
        msg_id = str(uuid4())
        text = "Внимание: дедлайн по математике переносится на 2026-11-05 18:00:00+00:00."
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (msg_id, self.user, self.source, "3", text),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    msg_id,
                    self.user,
                    "course",
                    "teacher-message",
                    "2026-10-27T11:00:00+00:00",
                    "source",
                ),
            )
            add_origins(c, self.user, "message", msg_id, [document_origin(self.document, "source")])
        result_model = Extraction(
            tasks=[],
            edits=[
                ExtractedEdit(
                    action="update_task",
                    task_id=task_id,
                    deadline="2026-11-05T18:00:00Z",
                    evidence="дедлайн по математике переносится на 2026-11-05 18:00:00+00:00",
                )
            ],
            needs_clarification=False,
        )
        model = AsyncMock(return_value=result_model)
        with patch("app.service.ai.generate", model):
            value = await extract_message(self.user, msg_id, "groq")
        self.assertEqual(value["status"], "needs_clarification")
        proposal_id = value["proposal_id"]
        # Verify task deadline is NOT mutated automatically
        with db() as c:
            row = c.execute(
                "SELECT deadline FROM tasks WHERE id=? AND user_id=?", (task_id, self.user)
            ).fetchone()
            self.assertEqual(row["deadline"], "2026-10-30T12:00:00+00:00")
        # Now apply the proposal
        apply_result = apply_proposal(self.user, proposal_id)
        self.assertEqual(apply_result["status"], "applied")
        with db() as c:
            row = c.execute(
                "SELECT deadline FROM tasks WHERE id=? AND user_id=?", (task_id, self.user)
            ).fetchone()
            self.assertEqual(row["deadline"], "2026-11-05T18:00:00+00:00")

    async def test_teacher_cancellation_creates_reviewable_proposal(self):
        # 1. Existing task
        task_id = None
        with db(write=True) as c:
            task = Task(
                title="Биология: лабораторная",
                deadline="2026-10-31T12:00:00Z",
                duration_minutes=60,
            )
            task_id = add_task(c, self.user, task, "scheduled")
        # 2. Teacher message with cancellation
        msg_id = str(uuid4())
        text = "Срочно: лабораторная по биологии отменяется."
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (msg_id, self.user, self.source, "4", text),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    msg_id,
                    self.user,
                    "course",
                    "teacher-message",
                    "2026-10-27T12:00:00+00:00",
                    "source",
                ),
            )
            add_origins(c, self.user, "message", msg_id, [document_origin(self.document, "source")])
        result_model = Extraction(
            tasks=[],
            edits=[
                ExtractedEdit(
                    action="cancel_task",
                    task_id=task_id,
                    evidence="лабораторная по биологии отменяется",
                )
            ],
            needs_clarification=False,
        )
        model = AsyncMock(return_value=result_model)
        with patch("app.service.ai.generate", model):
            value = await extract_message(self.user, msg_id, "groq")
        self.assertEqual(value["status"], "needs_clarification")
        proposal_id = value["proposal_id"]
        # Verify task is NOT cancelled automatically
        with db() as c:
            row = c.execute(
                "SELECT td.status FROM tasks t JOIN task_details td ON td.task_id=t.id AND td.user_id=t.user_id WHERE t.id=? AND t.user_id=?",
                (task_id, self.user),
            ).fetchone()
            self.assertEqual(row["status"], "scheduled")
        # Apply the proposal
        apply_result = apply_proposal(self.user, proposal_id)
        self.assertEqual(apply_result["status"], "applied")
        with db() as c:
            row = c.execute(
                "SELECT td.status FROM tasks t JOIN task_details td ON td.task_id=t.id AND td.user_id=t.user_id WHERE t.id=? AND t.user_id=?",
                (task_id, self.user),
            ).fetchone()
            self.assertEqual(row["status"], "cancelled")

    async def test_teacher_edit_with_invalid_evidence_or_bad_id_rejected(self):
        msg_id = str(uuid4())
        text = "Переносим дедлайн на завтра."
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (msg_id, self.user, self.source, "5", text),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    msg_id,
                    self.user,
                    "course",
                    "teacher-message",
                    "2026-10-27T13:00:00+00:00",
                    "source",
                ),
            )
            add_origins(c, self.user, "message", msg_id, [document_origin(self.document, "source")])
        # 1. Hallucinated evidence
        fake_edit = ExtractedEdit(
            action="update_task",
            task_id=str(uuid4()),
            deadline="2026-11-05T18:00:00Z",
            evidence="полностью выдуманная цитата",
        )
        model = AsyncMock(return_value=Extraction(tasks=[], edits=[fake_edit]))
        with patch("app.service.ai.generate", model):
            with self.assertRaises(HTTPException) as err:
                await extract_message(self.user, msg_id, "groq")
            self.assertEqual(err.exception.status_code, 502)
        # 2. Non-existent task id with valid evidence
        bad_id_edit = ExtractedEdit(
            action="update_task",
            task_id=str(uuid4()),
            deadline="2026-11-05T18:00:00Z",
            evidence="Переносим дедлайн на завтра.",
        )
        model = AsyncMock(return_value=Extraction(tasks=[], edits=[bad_id_edit]))
        with patch("app.service.ai.generate", model):
            with self.assertRaises(HTTPException) as err:
                await extract_message(self.user, msg_id, "groq")
            self.assertEqual(err.exception.status_code, 422)

    def context_task(
        self, title="Учебная задача", deadline="2030-01-10T10:00:00Z", *, allowed=True
    ):
        document = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, self.user, "private.txt", "txt", "{}", "private"),
            )
            c.execute(
                "INSERT INTO document_policy VALUES(?,?,?,?,?)",
                (self.user, document, int(allowed), None, None),
            )
            task = add_task(
                c, self.user, Task(title=title, deadline=deadline, duration_minutes=30), "scheduled"
            )
            add_origins(c, self.user, "task", task, [document_origin(document, "source")])
        return task, document

    async def test_extraction_excludes_revoked_tasks_and_marks_context_incomplete(self):
        restricted, _ = self.context_task("Секретная задача", "2030-01-01T10:00:00Z", allowed=False)
        permitted, _ = self.context_task("Разрешённая задача", "2030-01-02T10:00:00Z")
        model = AsyncMock(return_value=Extraction(needs_clarification=True))
        with patch("app.service.ai.generate", model):
            result = await extract_message(self.user, self.message, "groq")
        self.assertEqual(result["status"], "needs_clarification")
        payload = model.await_args.args[4]
        self.assertEqual([task["id"] for task in payload["open_tasks"]], [permitted])
        self.assertTrue(payload["open_tasks_incomplete"])
        self.assertNotIn(restricted, json.dumps(payload))
        self.assertNotIn("Секретная задача", json.dumps(payload, ensure_ascii=False))

    async def test_model_cannot_edit_unseen_owned_task(self):
        restricted, _ = self.context_task(allowed=False)
        model = AsyncMock(
            return_value=Extraction(
                edits=[ExtractedEdit(action="cancel_task", task_id=restricted, evidence=self.text)]
            )
        )
        with patch("app.service.ai.generate", model), self.assertRaises(HTTPException) as caught:
            await extract_message(self.user, self.message, "groq")
        self.assertEqual(caught.exception.status_code, 422)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM proposals WHERE user_id=?", (self.user,)).fetchone()
            )

    async def test_model_cannot_edit_task_omitted_by_context_limit(self):
        ids = []
        with db(write=True) as c:
            for day in range(1, 12):
                ids.append(
                    add_task(
                        c,
                        self.user,
                        Task(
                            title=f"Задача {day}",
                            deadline=f"2030-01-{day:02d}T10:00:00Z",
                            duration_minutes=30,
                        ),
                        "scheduled",
                    )
                )
        model = AsyncMock(
            return_value=Extraction(
                edits=[ExtractedEdit(action="cancel_task", task_id=ids[-1], evidence=self.text)]
            )
        )
        with patch("app.service.ai.generate", model), self.assertRaises(HTTPException) as caught:
            await extract_message(self.user, self.message, "groq")
        self.assertEqual(caught.exception.status_code, 422)
        payload = model.await_args.args[4]
        self.assertEqual(len(payload["open_tasks"]), 10)
        self.assertTrue(payload["open_tasks_incomplete"])

    async def test_task_permission_revocation_before_wire_discards_extraction(self):
        from app.ai import check_pre_wire_guards

        _, document = self.context_task()
        sent = []

        async def model(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,)
                )
            check_pre_wire_guards()
            sent.append(True)
            return self.result()

        with patch("app.service.ai.generate", model):
            result = await extract_message(self.user, self.message, "groq")
        self.assertEqual(result, {"status": "discarded"})
        self.assertEqual(sent, [])

    async def test_changed_task_or_new_task_discards_inflight_result(self):
        task, _ = self.context_task()

        async def change(*args, **kwargs):
            with db(write=True) as c:
                c.execute("UPDATE tasks SET title='Изменено' WHERE id=?", (task,))
            return self.result()

        with patch("app.service.ai.generate", change):
            self.assertEqual(
                await extract_message(self.user, self.message, "groq"), {"status": "discarded"}
            )

        async def add(*args, **kwargs):
            with db(write=True) as c:
                add_task(
                    c,
                    self.user,
                    Task(title="Новая", deadline="2030-01-02T10:00:00Z", duration_minutes=30),
                    "scheduled",
                )
            return self.result()

        with patch("app.service.ai.generate", add):
            self.assertEqual(
                await extract_message(self.user, self.message, "groq"), {"status": "discarded"}
            )
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM proposals WHERE user_id=?", (self.user,)).fetchone()
            )

    async def test_timezone_change_discards_relative_date_extraction(self):
        from app.models import Schedule
        from app.service import save_schedule

        async def change_zone(*args, **kwargs):
            with db(write=True) as c:
                save_schedule(c, self.user, Schedule(timezone="UTC", available_windows=[]))
            return self.result()

        with patch("app.service.ai.generate", change_zone):
            self.assertEqual(
                await extract_message(self.user, self.message, "groq"), {"status": "discarded"}
            )
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM proposals WHERE user_id=?", (self.user,)).fetchone()
            )

    async def test_extracted_task_inherits_all_used_task_origins(self):
        from app.provenance import allowed, origins_for

        _, document = self.context_task()
        candidate = self.result(duration_minutes=30).tasks[0]
        model = AsyncMock(return_value=Extraction(tasks=[candidate], needs_clarification=False))
        with patch("app.service.ai.generate", model):
            result = await extract_message(self.user, self.message, "groq")
        task = result["task_id"]
        with db(write=True) as c:
            origins = origins_for(c, self.user, "task", task)
            self.assertIn(document_origin(document, "source"), origins)
            self.assertTrue(allowed(c, self.user, origins))
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,))
            self.assertFalse(allowed(c, self.user, origins))

    async def test_proposal_becomes_unavailable_when_task_context_permission_is_revoked(self):
        _, document = self.context_task()
        result, _ = await self.extract()
        with db(write=True) as c:
            view = proposal_view(c, self.user, result["proposal_id"])
            self.assertEqual(view["status"], "pending")
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,))
            with self.assertRaises(HTTPException) as caught:
                proposal_view(c, self.user, result["proposal_id"])
            self.assertEqual(caught.exception.status_code, 403)

    async def test_teacher_title_edit_is_preserved_and_applied_after_confirmation(self):
        task, _ = self.context_task("Старая тема")
        edit = ExtractedEdit(
            action="update_task", task_id=task, title="Новая тема", evidence=self.text
        )
        value, _ = await self.extract(Extraction(edits=[edit]))
        with db(read_only=True) as c:
            view = proposal_view(c, self.user, value["proposal_id"])
            self.assertEqual(view["actions"][0]["task"]["title"], "Новая тема")
            self.assertEqual(
                c.execute("SELECT title FROM tasks WHERE id=?", (task,)).fetchone()["title"],
                "Старая тема",
            )
        self.assertEqual(apply_proposal(self.user, value["proposal_id"])["status"], "applied")
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT title FROM tasks WHERE id=?", (task,)).fetchone()["title"],
                "Новая тема",
            )

    async def test_unknown_teacher_deadline_requires_clarification_before_apply(self):
        from datetime import datetime, timezone

        task, _ = self.context_task()
        edit = ExtractedEdit(
            action="update_task", task_id=task, evidence=self.text, uncertain_fields=["deadline"]
        )
        value, _ = await self.extract(Extraction(edits=[edit], needs_clarification=True))
        proposal = value["proposal_id"]
        with self.assertRaises(HTTPException) as caught:
            apply_proposal(self.user, proposal)
        self.assertEqual(caught.exception.status_code, 422)
        with db(write=True) as c:
            view = proposal_view(c, self.user, proposal)
            self.assertEqual(view["issues"], [["deadline"]])
            with self.assertRaises(HTTPException) as invalid:
                edit_proposal(
                    c, self.user, proposal, 0, view["version"], {"deadline": "not-a-date"}
                )
            self.assertEqual(invalid.exception.status_code, 422)
            with self.assertRaises(HTTPException) as missing:
                edit_proposal(c, self.user, proposal, 0, view["version"], {"deadline": None})
            self.assertEqual(missing.exception.status_code, 422)
            edit_proposal(
                c,
                self.user,
                proposal,
                0,
                view["version"],
                {"deadline": datetime(2031, 1, 2, 10, tzinfo=timezone.utc)},
            )
        self.assertEqual(apply_proposal(self.user, proposal)["status"], "applied")
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT deadline FROM tasks WHERE id=?", (task,)).fetchone()["deadline"],
                "2031-01-02T10:00:00+00:00",
            )

    async def test_unspecified_teacher_update_does_not_guess_changed_field(self):
        task, _ = self.context_task()
        edit = ExtractedEdit(action="update_task", task_id=task, evidence=self.text)
        result, _ = await self.extract(Extraction(edits=[edit], needs_clarification=True))
        self.assertEqual(
            result, {"status": "needs_clarification", "reason": "EDIT_FIELD_UNSPECIFIED"}
        )
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM proposals WHERE user_id=?", (self.user,)).fetchone()
            )

    async def test_teacher_edit_subject_correction_is_not_silently_dropped(self):
        task, _ = self.context_task("Сохранить название")
        self.text = "Срок пятница, длительность 40 минут."
        with db(write=True) as c:
            c.execute("UPDATE messages SET text=? WHERE id=?", (self.text, self.message))
        edit = ExtractedEdit(
            action="update_task",
            task_id=task,
            duration_minutes=40,
            evidence=self.text,
            uncertain_fields=["subject"],
        )
        value, _ = await self.extract(Extraction(edits=[edit]))
        proposal = value["proposal_id"]
        with db(write=True) as c:
            view = proposal_view(c, self.user, proposal)
            edit_proposal(c, self.user, proposal, 0, view["version"], {"subject": "Биология"})
        self.assertEqual(apply_proposal(self.user, proposal)["status"], "applied")
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT t.title,t.minutes,d.subject FROM tasks t JOIN task_details d ON d.task_id=t.id WHERE t.id=?",
                (task,),
            ).fetchone()
            self.assertEqual(
                (row["title"], row["minutes"], row["subject"]),
                ("Сохранить название", 40, "Биология"),
            )

    async def test_ambiguous_cancellation_is_not_applied(self):
        task, _ = self.context_task()
        edit = ExtractedEdit(action="cancel_task", task_id=task, evidence=self.text)
        value, _ = await self.extract(Extraction(edits=[edit], needs_clarification=True))
        with self.assertRaises(HTTPException) as caught:
            apply_proposal(self.user, value["proposal_id"])
        self.assertEqual(caught.exception.status_code, 422)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT status FROM task_details WHERE task_id=?", (task,)).fetchone()[
                    "status"
                ],
                "scheduled",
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
