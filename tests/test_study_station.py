"""Saved study content remains gated by every recorded generation origin."""

import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.db import db, revision
from app.models import StudyPack, Task
from app.provenance import add_origins, document_origin, origins_for
from app.service import add_task, study_pack
from app.study_station import load, submit
from tests import test_stage1_privacy as fixture


class StudyStation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixture.Stage1Privacy.asyncSetUp(self)
        self.resource = str(uuid4())
        self.pack = StudyPack(
            title="Algebra",
            summary="Summary",
            slides=[{"title": "Practice", "bullets": ["2+2=4"]}],
            drills=[
                {
                    "id": "q",
                    "question": "2+2?",
                    "options": ["3", "4"],
                    "answer_index": 1,
                    "explanation": "Four",
                }
            ],
        )
        with db(write=True) as c:
            self.task = add_task(
                c,
                self.user,
                Task(title="Algebra", duration_minutes=30, deadline="2030-01-10T18:00:00Z"),
            )
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (self.resource, self.user, self.task, self.pack.model_dump_json()),
            )
            add_origins(
                c,
                self.user,
                "resource",
                self.resource,
                origins_for(c, self.user, "task", self.task) + [document_origin(self.document)],
            )

    asyncTearDown = fixture.Stage1Privacy.asyncTearDown
    make_document = fixture.Stage1Privacy.make_document

    def answer(self, index=1, request="answer", resource=None, user=None):
        with db(write=True) as c:
            return submit(
                c,
                user or self.user,
                self.task,
                "q",
                index,
                request,
                self.resource if resource is None else resource,
            )

    async def test_read_and_submit_require_all_recorded_origins(self):
        with db() as c:
            station = load(c, self.user, self.task, self.resource)
        self.assertEqual(station["pack"], self.pack)
        self.assertIn(
            {"kind": "document", "id": self.document, "name": "study.txt"}, station["sources"]
        )
        fixture.Stage1Privacy.revoke(self)
        for operation in (lambda: load_in_db(self.user, self.task), self.answer):
            with self.assertRaises(HTTPException) as caught:
                operation()
            self.assertEqual(caught.exception.status_code, 403)

    def test_study_station_includes_assignment_evidence_from_source(self):
        with db(write=True) as c:
            c.execute(
                "INSERT INTO task_evidence VALUES(?,?,?,?,?,?,?)",
                (
                    self.task,
                    self.user,
                    self.document,
                    str(uuid4()),
                    "Решить примеры 1-5",
                    "стр. 42",
                    "[]",
                ),
            )
        with db() as c:
            station = load(c, self.user, self.task, self.resource)
        self.assertIsNotNone(station["assignment_evidence"])
        self.assertEqual(station["assignment_evidence"]["quote"], "Решить примеры 1-5")
        self.assertEqual(station["assignment_evidence"]["locator"], "стр. 42")

    def test_assignment_evidence_requires_its_own_document_permission(self):
        evidence_document = self.make_document(self.user)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO task_evidence VALUES(?,?,?,?,?,?,?)",
                (self.task, self.user, evidence_document, str(uuid4()), "Quote", "стр. 1", "[]"),
            )
        with db() as c:
            station = load(c, self.user, self.task, self.resource)
        self.assertIn(document_origin(evidence_document), station["origins"])
        fixture.Stage1Privacy.revoke(self, evidence_document)
        with self.assertRaises(HTTPException) as error:
            load_in_db(self.user, self.task)
        self.assertEqual(error.exception.status_code, 403)

    async def test_api_exposes_recorded_sources_without_claiming_citations(self):
        import json

        from app.api_learning import station

        response = await station(self.task, self.user)
        body = json.loads(response.body)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertFalse(body["claim_citations_available"])
        self.assertIn(
            {"kind": "document", "id": self.document, "name": "study.txt"}, body["sources"]
        )
        fixture.Stage1Privacy.revoke(self)
        with self.assertRaises(HTTPException):
            await station(self.task, self.user)

    async def test_mindmap_uses_current_authorized_materials(self):
        import json

        from app.api_learning import mindmap

        response = await mindmap(self.task, self.resource, self.user)
        result = json.loads(response.body)
        self.assertEqual(result["root"]["label"], "Algebra")
        self.assertEqual(result["root"]["children"][0]["children"][0]["label"], "2+2=4")
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        fixture.Stage1Privacy.revoke(self)
        with self.assertRaises(HTTPException) as error:
            await mindmap(self.task, self.resource, self.user)
        self.assertEqual(error.exception.status_code, 403)

    async def test_mindmap_viewer_escapes_untrusted_labels(self):
        from app.mindmap_viewer import render

        html = render(
            {
                "stale": True,
                "root": {
                    "label": "<script>alert(1)</script>",
                    "children": [{"label": "Branch", "children": [{"label": "<img src=x>"}]}],
                },
            }
        )
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn("<img src=x>", html)
        self.assertIn("&lt;img src=x&gt;", html)
        self.assertIn("Content-Security-Policy", html)
        self.assertIn("могут устареть", html)

    async def test_mistake_history_respects_source_revocation(self):
        import json

        from app.api_learning import station
        from app.learning import drill_mistakes

        self.answer(index=0)
        self.assertEqual(drill_mistakes(self.user, self.task)[0]["correct_answer"], "4")
        response = await station(self.task, self.user)
        content = json.loads(response.body)
        self.assertEqual(content["review_question_ids"], ["q"])
        self.assertNotIn("answer_index", content["content"]["drills"][0])
        self.assertNotIn("explanation", content["content"]["drills"][0])
        with self.assertRaises(HTTPException) as denied:
            await station(self.task, self.other)
        self.assertEqual(denied.exception.status_code, 404)
        self.answer(index=1, request="corrected")
        self.assertEqual(drill_mistakes(self.user, self.task), [])
        self.assertEqual(
            json.loads((await station(self.task, self.user)).body)["review_question_ids"], []
        )
        fixture.Stage1Privacy.revoke(self)
        with self.assertRaises(HTTPException) as error:
            drill_mistakes(self.user, self.task)
        self.assertEqual(error.exception.status_code, 403)
        with self.assertRaises(HTTPException) as error:
            await station(self.task, self.user)
        self.assertEqual(error.exception.status_code, 403)

    async def test_legacy_resource_is_not_treated_as_manual_task_only(self):
        with db(write=True) as c:
            c.execute(
                "DELETE FROM artifact_origins WHERE user_id=? AND artifact_kind='resource'",
                (self.user,),
            )
        with self.assertRaises(HTTPException) as caught:
            load_in_db(self.user, self.task)
        self.assertEqual(caught.exception.detail["code"], "STUDY_PROVENANCE_REQUIRED")

    async def test_resource_version_and_owner_are_checked(self):
        for arguments, status in (({"resource": str(uuid4())}, 409), ({"user": self.other}, 404)):
            with self.assertRaises(HTTPException) as caught:
                self.answer(**arguments)
            self.assertEqual(caught.exception.status_code, status)

    async def test_answer_repeat_is_exact_and_changes_only_once(self):
        first = self.answer()
        with db() as c:
            after = revision(c, self.user)
        self.assertEqual(self.answer(), first)
        with db() as c:
            self.assertEqual(revision(c, self.user), after)
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM attempts WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )
        with self.assertRaises(HTTPException) as caught:
            self.answer(index=0)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_invalid_answer_types_do_not_create_attempts(self):
        for value in (-1, 2, True, "1", 1.0):
            with self.assertRaises(HTTPException) as caught:
                self.answer(index=value)
            self.assertEqual(caught.exception.status_code, 422)
        with db() as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM attempts WHERE user_id=?", (self.user,)).fetchone()
            )

    async def test_revoke_after_answer_blocks_retry_explanation(self):
        self.answer()
        fixture.Stage1Privacy.revoke(self)
        with self.assertRaises(HTTPException) as caught:
            self.answer()
        self.assertEqual(caught.exception.status_code, 403)

    async def test_resource_snapshot_carries_origins_and_legacy_overwrite_is_denied(self):
        from app.sync import apply_data, snapshot

        with db(write=True) as c:
            payload = snapshot(c, self.user, "resource", self.task)
            self.assertEqual(payload["id"], self.resource)
            self.assertIn(
                {**document_origin(self.document), "allowed": True},
                payload["provenance"]["origins"],
            )
            payload.pop("provenance")
            apply_data(c, self.user, "resource", self.task, payload, False)
        with self.assertRaises(HTTPException) as caught:
            load_in_db(self.user, self.task)
        self.assertEqual(caught.exception.status_code, 403)

    async def test_synced_content_change_requires_new_resource_version(self):
        from app.sync import apply_data, snapshot

        with db(write=True) as c:
            payload = snapshot(c, self.user, "resource", self.task)
            payload["content"]["drills"][0]["options"] = ["4", "3"]
            with self.assertRaises(HTTPException) as caught:
                apply_data(c, self.user, "resource", self.task, payload, False)
            self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(load_in_db(self.user, self.task)["pack"], self.pack)

    async def test_deleted_resource_uuid_cannot_be_imported_again(self):
        from app.sync import apply_data, snapshot

        with db(write=True) as c:
            payload = snapshot(c, self.user, "resource", self.task)
            apply_data(c, self.user, "resource", self.task, {}, True)
            for changed_content in (False, True):
                if changed_content:
                    payload["content"]["summary"] = "A different summary"
                with self.assertRaises(HTTPException) as caught:
                    apply_data(c, self.user, "resource", self.task, payload, False)
                self.assertEqual(caught.exception.status_code, 409)

    async def test_replacing_resource_retires_uuid_even_if_old_content_is_imported(self):
        from copy import deepcopy

        from app.sync import apply_data, snapshot

        with db(write=True) as c:
            old = snapshot(c, self.user, "resource", self.task)
            replacement = deepcopy(old)
            replacement["id"] = str(uuid4())
            replacement["content"]["summary"] = "New materials"
            apply_data(c, self.user, "resource", self.task, replacement, False)
            for changed_content in (False, True):
                if changed_content:
                    old["content"]["summary"] = "Altered old materials"
                with self.assertRaises(HTTPException) as caught:
                    apply_data(c, self.user, "resource", self.task, old, False)
                self.assertEqual(caught.exception.status_code, 409)
            self.assertEqual(load(c, self.user, self.task)["resource_id"], replacement["id"])

    async def test_task_delete_retires_resource_uuid_before_parent_recreation(self):
        from app.sync import apply_data, snapshot

        with db(write=True) as c:
            task = snapshot(c, self.user, "task", self.task)
            resource = snapshot(c, self.user, "resource", self.task)
            apply_data(c, self.user, "task", self.task, {}, True)
            apply_data(c, self.user, "task", self.task, task, False)
            with self.assertRaises(HTTPException) as caught:
                apply_data(c, self.user, "resource", self.task, resource, False)
            self.assertEqual(caught.exception.status_code, 409)

    async def test_retired_current_resource_never_returns_content(self):
        from app.provenance import retire_origin

        with db(write=True) as c:
            retire_origin(c, self.user, "resource", self.resource)
        with self.assertRaises(HTTPException) as caught:
            load_in_db(self.user, self.task)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_hosted_resource_sync_cannot_turn_asserted_permission_into_grant(self):
        from app.sync import apply_data, snapshot

        with db() as c:
            payload = snapshot(c, self.user, "resource", self.task)
        fixture.Stage1Privacy.revoke(self)
        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}):
            with db(write=True) as c:
                apply_data(c, self.user, "resource", self.task, payload, False)
            with self.assertRaises(HTTPException) as caught:
                load_in_db(self.user, self.task)
        self.assertEqual(caught.exception.status_code, 403)

    async def test_device_resource_policy_deny_wins_over_older_allow(self):
        from app.study_progress_sync import apply_progress
        from app.sync import apply_remote_policy, snapshot

        # Open the selected test engine before emulating a device's policy
        # semantics: node_role=device normally selects its separate SQLite DB.
        with db(write=True) as c:
            payload = snapshot(c, self.user, "resource", self.task)
            task_payload = snapshot(c, self.user, "task", self.task)
            with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "device"}):
                # This simulated protocol-3 device has already received the
                # task's canonical progress; test resource policy independently
                # of the separate unknown-progress upgrade guard.
                apply_progress(
                    c,
                    self.user,
                    {
                        "entity_type": "task",
                        "entity_id": self.task,
                        "seq": 20,
                        "deleted": False,
                        "payload": task_payload,
                    },
                )
                remote = {
                    "entity_type": "resource",
                    "entity_id": self.task,
                    "deleted": False,
                    "seq": 20,
                    "payload": payload,
                }
                payload["provenance"]["policy_revision"] = 20
                for origin in payload["provenance"]["origins"]:
                    if origin["kind"] == "document":
                        origin["allowed"] = False
                apply_remote_policy(c, self.user, remote)
                payload["provenance"]["policy_revision"] = 19
                for origin in payload["provenance"]["origins"]:
                    origin["allowed"] = True
                apply_remote_policy(c, self.user, remote)
                with self.assertRaises(HTTPException) as caught:
                    load(c, self.user, self.task)
                self.assertEqual(caught.exception.status_code, 403)

    async def test_generation_records_task_and_independent_retrieved_document_origins(self):
        with db(write=True) as c:
            c.execute("DELETE FROM resources WHERE id=? AND user_id=?", (self.resource, self.user))
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)", (self.user, "groq", "study", 9999999999)
            )
            chunk = {
                "id": str(uuid4()),
                "document_id": self.document,
                "ordinal": 0,
                "text": self.quote,
            }
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                (chunk["id"], self.user, self.document, 0, self.quote),
            )
        with (
            patch("app.knowledge.retrieve", AsyncMock(return_value={"items": [chunk]})),
            patch("app.service.ai.generate", AsyncMock(return_value=self.pack)),
        ):
            await study_pack(self.user, self.task, "groq")
        station = load_in_db(self.user, self.task)
        self.assertIn(document_origin(self.document), station["origins"])
        fixture.Stage1Privacy.revoke(self)
        with self.assertRaises(HTTPException):
            load_in_db(self.user, self.task)

    async def test_generation_separates_verified_assignment_from_retrieval(self):
        import json

        with db(write=True) as c:
            c.execute("DELETE FROM resources WHERE id=? AND user_id=?", (self.resource, self.user))
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)", (self.user, "groq", "study", 9999999999)
            )
            c.execute(
                "INSERT INTO task_lineage VALUES(?,?,?)", (self.task, self.user, self.document)
            )
            c.execute(
                "INSERT INTO task_evidence VALUES(?,?,?,?,?,?,?)",
                (
                    self.task,
                    self.user,
                    self.document,
                    str(uuid4()),
                    self.quote,
                    "Страница 1",
                    json.dumps(["deadline"]),
                ),
            )
        with (
            patch("app.knowledge.retrieve", AsyncMock(return_value={"items": []})),
            patch("app.service.ai.generate", AsyncMock(return_value=self.pack)) as model,
        ):
            await study_pack(self.user, self.task, "groq")
        prompt, payload = model.await_args.args[3:5]
        self.assertIn("Primary evidence", prompt)
        self.assertEqual(payload["primary_evidence"]["quote"], self.quote)
        self.assertEqual(payload["primary_evidence"]["locator"], "Страница 1")
        self.assertEqual(payload["primary_evidence"]["corrected_fields"], ["deadline"])
        self.assertEqual(payload["supplementary_sources"], [])
        self.assertNotIn("text", payload["primary_evidence"])

    async def test_generation_rejects_changed_assignment_evidence_before_save(self):
        import json

        with db(write=True) as c:
            c.execute("DELETE FROM resources WHERE id=? AND user_id=?", (self.resource, self.user))
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)", (self.user, "groq", "study", 9999999999)
            )
            c.execute(
                "INSERT INTO task_lineage VALUES(?,?,?)", (self.task, self.user, self.document)
            )
            c.execute(
                "INSERT INTO task_evidence VALUES(?,?,?,?,?,?,?)",
                (
                    self.task,
                    self.user,
                    self.document,
                    str(uuid4()),
                    self.quote,
                    "Страница 1",
                    json.dumps([]),
                ),
            )

        async def change_evidence(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE task_evidence SET locator=? WHERE user_id=? AND task_id=?",
                    ("Страница 2", self.user, self.task),
                )
            return self.pack

        with (
            patch("app.knowledge.retrieve", AsyncMock(return_value={"items": []})),
            patch("app.service.ai.generate", side_effect=change_evidence),
            self.assertRaises(HTTPException) as error,
        ):
            await study_pack(self.user, self.task, "groq")
        self.assertEqual(error.exception.status_code, 409)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM resources WHERE user_id=? AND task_id=?", (self.user, self.task)
                ).fetchone()
            )

    async def test_generation_uses_only_verified_message_excerpt(self):
        import json

        from app.source_evidence import save

        message = str(uuid4())
        with db(write=True) as c:
            c.execute("DELETE FROM resources WHERE id=? AND user_id=?", (self.resource, self.user))
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)", (self.user, "groq", "study", 9999999999)
            )
            source = c.execute(
                "SELECT source_id FROM document_policy WHERE user_id=? AND document_id=?",
                (self.user, self.document),
            ).fetchone()["source_id"]
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (
                    message,
                    self.user,
                    source,
                    "event-study",
                    self.quote + " Private unrelated text.",
                ),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (message, self.user, "77", "event-study", "2030-01-01", "agent"),
            )
            c.execute(
                "UPDATE tasks SET message_id=? WHERE user_id=? AND id=?",
                (message, self.user, self.task),
            )
            save(c, self.user, self.task, message, self.quote, corrected_fields=("title",))
        with (
            patch("app.knowledge.retrieve", AsyncMock(return_value={"items": []})),
            patch("app.service.ai.generate", AsyncMock(return_value=self.pack)) as model,
        ):
            await study_pack(self.user, self.task, "groq")
        payload = model.await_args.args[4]
        self.assertEqual(
            payload["primary_evidence"],
            {"kind": "message", "quote": self.quote, "corrected_fields": ["title"]},
        )
        self.assertNotIn("Private unrelated text", json.dumps(payload, ensure_ascii=False))

    async def test_regeneration_archives_attempts_and_rechecks_permissions(self):
        import json

        from app.api_learning import study_version, study_versions

        self.answer(index=0)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)", (self.user, "groq", "study", 9999999999)
            )
        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}),
            patch("app.knowledge.retrieve", AsyncMock(return_value={"items": []})),
            patch("app.service.ai.generate", AsyncMock(return_value=self.pack)) as model,
        ):
            result = await study_pack(
                self.user,
                self.task,
                "groq",
                expected_resource=self.resource,
                regeneration_id="regen-1",
            )
            self.assertNotEqual(result["resource_id"], self.resource)
            with self.assertRaises(HTTPException) as reused:
                with db(write=True) as c:
                    submit(c, self.user, self.task, "q", 1, "answer", result["resource_id"])
            self.assertEqual(reused.exception.status_code, 409)
            self.assertEqual(
                (
                    await study_pack(
                        self.user,
                        self.task,
                        "groq",
                        expected_resource=self.resource,
                        regeneration_id="regen-1",
                    )
                )["status"],
                "already_regenerated",
            )
            self.assertEqual(model.await_count, 1)
            with self.assertRaises(HTTPException) as stale:
                await study_pack(
                    self.user,
                    self.task,
                    "groq",
                    expected_resource=self.resource,
                    regeneration_id="regen-2",
                )
            self.assertEqual(stale.exception.status_code, 409)
            response = await study_version(self.task, self.resource, 0, self.user)
            body = json.loads(response.body)
            self.assertEqual(len(body["attempts"]), 1)
            self.assertFalse(body["attempts"][0]["correct"])
            self.assertNotIn("answer_index", body["content"]["drills"][0])
            self.assertEqual(response.headers["cache-control"], "private, no-store")
            self.assertEqual(
                len(json.loads((await study_versions(self.task, 0, self.user)).body)["items"]), 1
            )
            with self.assertRaises(HTTPException) as foreign:
                await study_version(self.task, self.resource, 0, self.other)
            self.assertEqual(foreign.exception.status_code, 404)
            fixture.Stage1Privacy.revoke(self)
            with self.assertRaises(HTTPException) as revoked:
                await study_version(self.task, self.resource, 0, self.user)
            self.assertEqual(revoked.exception.status_code, 403)
            self.assertEqual(
                json.loads((await study_versions(self.task, 0, self.user)).body)["items"], []
            )
        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "device"}),
            self.assertRaises(HTTPException) as device,
        ):
            await study_version(self.task, self.resource, 0, self.user)
        self.assertEqual(device.exception.detail["code"], "STUDY_HISTORY_SERVER_ONLY")

    async def test_sync_replacement_retains_attempts_but_delete_erases_them(self):
        from copy import deepcopy

        from app.sync import apply_data, snapshot

        self.answer(index=0)
        with db(write=True) as c:
            replacement = deepcopy(snapshot(c, self.user, "resource", self.task))
            replacement["id"] = str(uuid4())
            apply_data(c, self.user, "resource", self.task, replacement, False)
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM study_pack_attempts WHERE user_id=? AND resource_id=?",
                    (self.user, self.resource),
                ).fetchone()["n"],
                1,
            )
            self.assertIsNotNone(
                c.execute(
                    "SELECT id FROM study_pack_versions WHERE user_id=? AND id=?",
                    (self.user, self.resource),
                ).fetchone()
            )
            apply_data(c, self.user, "task", self.task, {}, True)
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM study_pack_attempts WHERE user_id=? AND resource_id=?",
                    (self.user, self.resource),
                ).fetchone()["n"],
                0,
            )
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM study_pack_versions WHERE user_id=? AND id=?",
                    (self.user, self.resource),
                ).fetchone()
            )

    async def test_regeneration_job_deduplicates_and_executes_in_worker(self):
        from app.api_learning import Regenerate, regenerate
        from app.worker import dispatch

        with db(write=True) as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)", (self.user, "groq", "study", 9999999999)
            )
        body = Regenerate(
            provider="groq",
            expected_resource=self.resource,
            request_id="queued-1",
            confirm_regeneration=True,
        )
        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}),
            patch("app.knowledge.retrieve", AsyncMock(return_value={"items": []})),
            patch("app.service.ai.generate", AsyncMock(return_value=self.pack)) as model,
        ):
            queued = await regenerate(self.task, body, self.user)
            self.assertEqual(queued, await regenerate(self.task, body, self.user))
            conflict = body.model_copy(update={"provider": "gemini"})
            with self.assertRaises(HTTPException) as error:
                await regenerate(self.task, conflict, self.user)
            self.assertEqual(error.exception.status_code, 409)
            with db(read_only=True) as c:
                job = dict(
                    c.execute(
                        "SELECT * FROM jobs WHERE id=? AND user_id=?", (queued["job_id"], self.user)
                    ).fetchone()
                )
            first = await dispatch(job)
            second = await dispatch(job)
            self.assertEqual(first["resource_id"], second["resource_id"])
            self.assertEqual(second["status"], "already_regenerated")
            self.assertEqual(model.await_count, 1)

    async def test_failed_regeneration_rolls_back_archive_and_attempts(self):
        self.answer(index=0)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)", (self.user, "groq", "study", 9999999999)
            )
        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}),
            patch("app.knowledge.retrieve", AsyncMock(return_value={"items": []})),
            patch("app.service.ai.generate", AsyncMock(return_value=self.pack)),
            patch("app.provenance.add_origins", side_effect=RuntimeError("synthetic failure")),
            self.assertRaises(RuntimeError),
        ):
            await study_pack(
                self.user,
                self.task,
                "groq",
                expected_resource=self.resource,
                regeneration_id="rollback-1",
            )
        with db(read_only=True) as c:
            self.assertIsNotNone(
                c.execute(
                    "SELECT id FROM resources WHERE user_id=? AND id=?", (self.user, self.resource)
                ).fetchone()
            )
            self.assertIsNotNone(
                c.execute(
                    "SELECT id FROM attempts WHERE user_id=? AND resource_id=?",
                    (self.user, self.resource),
                ).fetchone()
            )
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM study_pack_versions WHERE user_id=? AND id=?",
                    (self.user, self.resource),
                ).fetchone()
            )
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM study_pack_attempts WHERE user_id=? AND resource_id=?",
                    (self.user, self.resource),
                ).fetchone()
            )

    async def test_manual_task_cannot_generate_after_chat_binding_is_revoked(self):
        with db(write=True) as c:
            c.execute("DELETE FROM resources WHERE id=? AND user_id=?", (self.resource, self.user))
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "study", 9999999999),
            )
            source = c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=? AND user_id=?",
                (self.document, self.user),
            ).fetchone()["source_id"]

        def revoke():
            with db(write=True) as c:
                c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (source,))

        for phase in ("retrieval", "inference"):
            with db(write=True) as c:
                c.execute("UPDATE source_options SET enabled=1 WHERE source_id=?", (source,))

            async def retrieve(*args, phase=phase):
                if phase == "retrieval":
                    revoke()
                return {"items": []}

            async def generate(*args, **kwargs):
                revoke()
                return self.pack

            with (
                patch("app.knowledge.retrieve", side_effect=retrieve),
                patch("app.service.ai.generate", side_effect=generate) as model,
                self.assertRaises(HTTPException) as caught,
            ):
                await study_pack(self.user, self.task, "groq", binding=(source, "77"))
            self.assertEqual(caught.exception.status_code, 403)
            self.assertEqual(model.await_count, 0 if phase == "retrieval" else 1)
            with db() as c:
                self.assertIsNone(
                    c.execute("SELECT 1 FROM resources WHERE user_id=?", (self.user,)).fetchone()
                )


def load_in_db(user, task):
    with db() as c:
        return load(c, user, task)


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class StudyStationPostgreSQL(StudyStation):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        cls.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()

    def test_version_tables_are_backend_only(self):
        with db(read_only=True) as c:
            rows = c.execute(
                "SELECT c.relname,c.relrowsecurity,has_table_privilege('anon',c.oid,'SELECT') AS anon_read,has_table_privilege('authenticated',c.oid,'SELECT') AS auth_read FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname IN ('study_pack_versions','study_pack_attempts','study_pack_regenerations')"
            ).fetchall()
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertTrue(row["relrowsecurity"])
            self.assertFalse(row["anon_read"])
            self.assertFalse(row["auth_read"])
