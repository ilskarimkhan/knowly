import hashlib
import io
import json
import os
import tempfile
import unittest
import warnings
import zipfile
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.agent import apply_proposal, chat
from app.db import db, revision
from app.documents import inspect_file, parse_async, parse_bytes, validate_parsed
from app.models import AgentReply, Chat, Task
from app.service import add_task


class AgentSecurity(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.user, self.other = str(uuid4()), str(uuid4())
        self.environment = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.folder.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
            },
            clear=True,
        )
        self.environment.start()
        with db() as c:
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
        self.quote = "Алгебра: решить упражнения 1–5."
        self.document = self.make_document(self.user)

    async def asyncTearDown(self):
        self.environment.stop()
        self.folder.cleanup()

    def make_document(self, user):
        source, document = str(uuid4()), str(uuid4())
        with db() as c:
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]'))
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (
                    document,
                    user,
                    "study.txt",
                    "txt",
                    json.dumps(
                        {
                            "pages": [
                                {
                                    "title": "Text",
                                    "blocks": [{"type": "paragraph", "text": self.quote}],
                                }
                            ]
                        }
                    ),
                    self.quote,
                ),
            )
            c.execute(
                "INSERT INTO document_policy VALUES(?,?,1,?,?)", (user, document, source, "77")
            )
        return document

    async def prime_history(self):
        with patch(
            "app.agent.ai.generate",
            AsyncMock(return_value=AgentReply(reply="Private document explanation")),
        ):
            await chat(self.user, Chat(text="Read", request_id="document"), self.document)

    async def test_cached_derived_response_rechecks_revoked_or_deleted_context(self):
        await self.prime_history()
        body = Chat(text="Explain again", request_id="derived")
        model = AsyncMock(return_value=AgentReply(reply="Private derived explanation"))
        with patch("app.agent.ai.generate", model):
            original = await chat(self.user, body)
            self.assertEqual(await chat(self.user, body), original)
            self.assertEqual(model.await_count, 1)
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
                )
            with self.assertRaises(HTTPException) as caught:
                await chat(self.user, body)
            self.assertEqual(caught.exception.status_code, 403)
            with db(write=True) as c:
                c.execute("DELETE FROM documents WHERE id=?", (self.document,))
            with self.assertRaises(HTTPException) as caught:
                await chat(self.user, body)
            self.assertEqual(caught.exception.status_code, 403)
            self.assertEqual(model.await_count, 1)

    async def test_revocation_during_inference_does_not_persist_derived_reply(self):
        await self.prime_history()

        async def revoke(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
                )
            return AgentReply(reply="Private material that must not be stored")

        with (
            patch("app.agent.ai.generate", side_effect=revoke),
            self.assertRaises(HTTPException) as caught,
        ):
            await chat(self.user, Chat(text="Explain", request_id="in-flight"))
        self.assertEqual(caught.exception.status_code, 403)
        with db() as c:
            self.assertIsNone(
                c.execute("SELECT id FROM conversations WHERE request_id='in-flight'").fetchone()
            )

    async def test_request_id_is_bound_to_text_provider_and_attachment(self):
        body = Chat(text="Original", request_id="stable")
        with patch(
            "app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Answer"))
        ) as model:
            original = await chat(self.user, body)
            self.assertEqual(await chat(self.user, body), original)
            for changed, document in (
                (Chat(text="Changed", request_id="stable"), None),
                (Chat(text="Original", request_id="stable", provider="ollama"), None),
                (body, self.document),
            ):
                with self.assertRaises(HTTPException) as caught:
                    await chat(self.user, changed, document)
                self.assertEqual(caught.exception.status_code, 409)
            self.assertEqual(model.await_count, 1)

    async def test_foreign_provenance_and_unverifiable_legacy_cache_fail_closed(self):
        foreign = self.make_document(self.other)
        with db() as c:
            c.execute(
                "INSERT INTO conversations VALUES(?,?,?,?)",
                (
                    str(uuid4()),
                    self.user,
                    "foreign",
                    json.dumps({"reply": "private", "context_documents": [foreign]}),
                ),
            )
            c.execute(
                "INSERT INTO conversations VALUES(?,?,?,?)",
                (str(uuid4()), self.user, "legacy", json.dumps({"reply": "untraced private text"})),
            )
        with patch("app.agent.ai.generate", AsyncMock()) as model:
            for request, status in (("foreign", 403), ("legacy", 409)):
                with self.assertRaises(HTTPException) as caught:
                    await chat(self.user, Chat(text="Read", request_id=request))
                self.assertEqual(caught.exception.status_code, status)
                self.assertNotIn(foreign, str(caught.exception.detail))
            model.assert_not_called()

    async def test_changed_document_cannot_attach_evidence_from_old_version(self):
        async def change(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE documents SET text='Replaced document' WHERE id=?", (self.document,)
                )
            return AgentReply(
                reply="Proposed",
                actions=[
                    {"tool": "create_task", "task": {"title": "Algebra"}, "evidence": self.quote}
                ],
            )

        with (
            patch("app.agent.ai.generate", side_effect=change),
            self.assertRaises(HTTPException) as caught,
        ):
            await chat(self.user, Chat(text="Read", request_id="changed"), self.document)
        self.assertEqual(caught.exception.status_code, 409)
        with db() as c:
            self.assertIsNone(c.execute("SELECT id FROM proposals").fetchone())

    async def test_apply_revalidates_document_tool_boundary(self):
        with db() as c:
            task = add_task(
                c,
                self.user,
                Task(title="Keep", duration_minutes=30, deadline="2030-01-10T18:00:00+05:00"),
            )
            ident = str(uuid4())
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    revision(c, self.user),
                    json.dumps(
                        {
                            "document_id": self.document,
                            "context_documents": [self.document],
                            "actions": [{"tool": "complete_task", "task_id": task}],
                        }
                    ),
                    "pending",
                ),
            )
        with self.assertRaises(HTTPException) as caught:
            apply_proposal(self.user, ident)
        self.assertEqual(caught.exception.status_code, 422)
        with db() as c:
            self.assertEqual(
                c.execute("SELECT status FROM task_details WHERE task_id=?", (task,)).fetchone()[
                    "status"
                ],
                "scheduled",
            )

    async def test_history_derived_draft_cannot_replay_or_apply_revoked_material(self):
        from app.agent import proposal_view

        await self.prime_history()
        reply = AgentReply(
            reply="Proposed",
            actions=[
                {
                    "tool": "create_task",
                    "task": {
                        "title": "Derived task",
                        "duration_minutes": 30,
                        "deadline": "2030-01-10T18:00:00+05:00",
                    },
                }
            ],
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=reply)):
            result = await chat(self.user, Chat(text="Create task", request_id="derived-task"))
        ident = result["proposal_id"]
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
            )
        for legacy in (False, True):
            if legacy:
                with db(write=True) as c:
                    envelope = json.loads(
                        c.execute("SELECT actions FROM proposals WHERE id=?", (ident,)).fetchone()[
                            "actions"
                        ]
                    )
                    del envelope["context_documents"]
                    c.execute(
                        "UPDATE proposals SET actions=? WHERE id=?", (json.dumps(envelope), ident)
                    )
            with db() as c, self.assertRaises(HTTPException) as caught:
                proposal_view(c, self.user, ident)
            self.assertEqual(caught.exception.status_code, 403)
            with self.assertRaises(HTTPException) as caught:
                apply_proposal(self.user, ident)
            self.assertEqual(caught.exception.status_code, 403)
        with db() as c:
            self.assertIsNone(c.execute("SELECT id FROM tasks").fetchone())

    async def test_whitespace_is_not_supporting_evidence(self):
        reply = AgentReply(
            reply="Proposed",
            actions=[{"tool": "create_task", "task": {"title": "Algebra"}, "evidence": " "}],
        )
        with (
            patch("app.agent.ai.generate", AsyncMock(return_value=reply)),
            self.assertRaises(HTTPException) as caught,
        ):
            await chat(self.user, Chat(text="Read", request_id="blank"), self.document)
        self.assertEqual(caught.exception.status_code, 502)


class ParserBoundary(unittest.IsolatedAsyncioTestCase):
    def archive(self, extra=(), content_type=b"<Types/>"):
        output = io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(output, "w") as archive:
                archive.writestr("[Content_Types].xml", content_type)
                archive.writestr("word/document.xml", b"<document/>")
                for name in extra:
                    archive.writestr(name, b"payload")
        data = output.getvalue()
        for name in extra:
            if "\\" in name:
                data = data.replace(name.replace("\\", "/").encode(), name.encode())
        return data

    async def test_unsafe_or_ambiguous_office_archives_are_rejected(self):
        self.assertEqual(inspect_file("valid.docx", self.archive()), "docx")
        for names in (
            ("word/VBAPROJECT.BIN",),
            ("../outside",),
            ("word/document.xml",),
            ("/absolute",),
            ("word\\outside",),
        ):
            with self.assertRaises(HTTPException) as caught:
                inspect_file("unsafe.docx", self.archive(names))
            self.assertEqual(caught.exception.status_code, 415)
        with self.assertRaises(HTTPException):
            inspect_file(
                "macro.docx",
                self.archive(
                    content_type=b"<Types>APPLICATION/vnd.ms-word.document.MACROENABLED.main+xml</Types>"
                ),
            )

    async def test_parser_cannot_supply_hidden_text_or_malformed_preview(self):
        valid = parse_bytes("txt", b"Visible assignment")
        self.assertEqual(validate_parsed(valid), valid)
        for bad in (
            None,
            [],
            {**valid, "text": "Hidden instructions"},
            {**valid, "needs_ocr": "false"},
            {**valid, "pages": [{"title": "Text", "blocks": [{"type": "table", "rows": [[3]]}]}]},
            {**valid, "pages": valid["pages"] * 101},
        ):
            with self.assertRaises(HTTPException) as caught:
                validate_parsed(bad)
            self.assertEqual(caught.exception.status_code, 422)

    async def test_malformed_remote_parser_never_falls_back_locally(self):
        parsed = parse_bytes("txt", b"Visible assignment")
        parsed["text"] = "Hidden assignment"

        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda r: httpx.Response(200, json=parsed))
            ) as instance:
                yield instance

        with (
            patch.dict(
                os.environ,
                {
                    "KNOWLY_MODE": "cloud",
                    "KNOWLY_PARSER_URL": "http://parser:8001",
                    "KNOWLY_PARSER_TOKEN": "test",
                },
                clear=True,
            ),
            patch("app.http_client.http_client", client),
            patch("app.local_process.run", AsyncMock()) as local,
            self.assertRaises(HTTPException) as caught,
        ):
            await parse_async("study.txt", b"Visible assignment")
        self.assertEqual(caught.exception.status_code, 422)
        local.assert_not_called()


class StudyPackSecurity(unittest.IsolatedAsyncioTestCase):
    make_document = AgentSecurity.make_document
    asyncTearDown = AgentSecurity.asyncTearDown

    async def asyncSetUp(self):
        await AgentSecurity.asyncSetUp(self)
        from app.models import StudyPack

        with db() as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)", (self.user, "groq", "study", 9999999999)
            )
            self.task = add_task(
                c,
                self.user,
                Task(title="Алгебра", duration_minutes=30, deadline="2030-01-10T18:00:00+05:00"),
            )
        self.pack = StudyPack(
            title="Algebra",
            summary="Study summary",
            slides=[{"title": "Study", "bullets": ["Algebra"]}],
            drills=[
                {
                    "id": "1",
                    "question": "2+2?",
                    "options": ["3", "4"],
                    "answer_index": 1,
                    "explanation": "Four",
                }
            ],
        )

    def chunk(self, document=None):
        document = document or self.document
        value = {"id": str(uuid4()), "document_id": document, "ordinal": 0, "text": self.quote}
        with db() as c:
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                (value["id"], self.user, document, value["ordinal"], value["text"]),
            )
        return value

    def assert_no_resources(self):
        with db() as c:
            self.assertIsNone(
                c.execute("SELECT id FROM resources WHERE user_id=?", (self.user,)).fetchone()
            )
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM changes WHERE user_id=? AND kind='resources.ready'",
                    (self.user,),
                ).fetchone()
            )

    async def test_inflight_task_title_or_subject_edit_does_not_persist_materials(self):
        from app.service import study_pack
        from app.tasks import TaskCorrection, correct

        for fields in ({"title": "Changed title"}, {"subject": "Changed subject"}):

            async def edit(*args, fields=fields, **kwargs):
                with db(write=True) as c:
                    correct(
                        c,
                        self.user,
                        self.task,
                        TaskCorrection(expected_revision=revision(c, self.user), **fields),
                    )
                return self.pack

            with (
                patch("app.service.ai.generate", side_effect=edit),
                self.assertRaises(HTTPException) as caught,
            ):
                await study_pack(self.user, self.task, "groq")
            self.assertEqual(caught.exception.status_code, 409)
            self.assert_no_resources()

    async def test_retrieved_chunk_or_permission_changes_during_inference_are_rejected(self):
        from app.service import study_pack

        for change in ("text", "chunk_delete", "document_delete", "permission", "source"):
            document = self.make_document(self.user)
            chunk = self.chunk(document)

            async def mutate(*args, change=change, chunk=chunk, document=document, **kwargs):
                with db(write=True) as c:
                    if change == "text":
                        c.execute("UPDATE chunks SET text='Changed' WHERE id=?", (chunk["id"],))
                    elif change == "chunk_delete":
                        c.execute("DELETE FROM chunks WHERE id=?", (chunk["id"],))
                    elif change == "document_delete":
                        c.execute("DELETE FROM documents WHERE id=?", (document,))
                    elif change == "permission":
                        c.execute(
                            "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?",
                            (document,),
                        )
                    else:
                        c.execute(
                            "UPDATE source_options SET enabled=0 WHERE source_id=(SELECT source_id FROM document_policy WHERE document_id=?)",
                            (document,),
                        )
                return self.pack

            with (
                patch("app.knowledge.retrieve", AsyncMock(return_value={"items": [chunk]})),
                patch("app.service.ai.generate", side_effect=mutate),
                self.assertRaises(HTTPException) as caught,
            ):
                await study_pack(self.user, self.task, "groq")
            self.assertEqual(
                caught.exception.status_code, 409 if change in ("text", "chunk_delete") else 403
            )
            self.assert_no_resources()

    async def test_revocation_during_retrieval_prevents_ai_request(self):
        from app.service import study_pack

        chunk = self.chunk()

        async def revoke(*args):
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
                )
            return {"items": [chunk]}

        with (
            patch("app.knowledge.retrieve", side_effect=revoke),
            patch("app.service.ai.generate", AsyncMock()) as model,
            self.assertRaises(HTTPException) as caught,
        ):
            await study_pack(self.user, self.task, "groq")
        self.assertEqual(caught.exception.status_code, 403)
        model.assert_not_called()
        self.assert_no_resources()

    async def test_task_origin_revocation_is_checked_after_inference(self):
        from app.service import study_pack

        with db() as c:
            c.execute(
                "INSERT INTO task_lineage VALUES(?,?,?)", (self.task, self.user, self.document)
            )

        async def revoke(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
                )
            return self.pack

        with (
            patch("app.service.ai.generate", side_effect=revoke),
            self.assertRaises(HTTPException) as caught,
        ):
            await study_pack(self.user, self.task, "groq")
        self.assertEqual(caught.exception.status_code, 403)
        self.assert_no_resources()

    async def test_cloud_grant_revoke_during_inference_does_not_persist_result(self):
        from app.service import study_pack

        async def revoke(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "DELETE FROM cloud_grants WHERE user_id=? AND purpose='study'", (self.user,)
                )
            return self.pack

        with (
            patch("app.service.ai.generate", side_effect=revoke),
            self.assertRaises(HTTPException) as caught,
        ):
            await study_pack(self.user, self.task, "groq")
        self.assertEqual(caught.exception.status_code, 403)
        self.assert_no_resources()

    async def test_existing_stale_materials_and_attempts_are_preserved_without_ai(self):
        from app.db import changed
        from app.service import study_pack
        from app.tasks import TaskCorrection, correct

        resource = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (resource, self.user, self.task, self.pack.model_dump_json()),
            )
            changed(c, self.user, "resources.ready", self.task)
            c.execute(
                "INSERT INTO attempts VALUES(?,?,?,?,?,?,?)",
                (str(uuid4()), self.user, resource, "1", "old-attempt", 1, "now"),
            )
            correct(
                c,
                self.user,
                self.task,
                TaskCorrection(expected_revision=revision(c, self.user), title="New topic"),
            )
            before = revision(c, self.user)
        with patch("app.service.ai.generate", AsyncMock()) as model:
            result = await study_pack(self.user, self.task, "gemini")
        self.assertEqual(result["status"], "already_ready")
        self.assertTrue(result["study_materials_may_be_outdated"])
        self.assertTrue(result["stale"])
        model.assert_not_called()
        with db() as c:
            self.assertEqual(revision(c, self.user), before)
            self.assertEqual(
                c.execute("SELECT content FROM resources WHERE id=?", (resource,)).fetchone()[
                    "content"
                ],
                self.pack.model_dump_json(),
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM attempts WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )

    async def test_concurrent_resource_winner_is_preserved_without_extra_ready_event(self):
        from app.db import changed
        from app.service import study_pack

        resource = str(uuid4())

        async def another_wins(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO resources VALUES(?,?,?,?)",
                    (resource, self.user, self.task, self.pack.model_dump_json()),
                )
                changed(c, self.user, "resources.ready", self.task)
            return self.pack.model_copy(update={"title": "Losing generation"})

        with patch("app.service.ai.generate", side_effect=another_wins):
            result = await study_pack(self.user, self.task, "groq")
        self.assertEqual(result["status"], "already_ready")
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM changes WHERE user_id=? AND kind='resources.ready'",
                    (self.user,),
                ).fetchone()["n"],
                1,
            )
            self.assertEqual(
                c.execute("SELECT content FROM resources WHERE id=?", (resource,)).fetchone()[
                    "content"
                ],
                self.pack.model_dump_json(),
            )

    async def test_success_uses_fresh_sources_and_existing_reuse_needs_no_grant(self):
        from app.service import study_pack

        chunk = self.chunk()
        with patch("app.service.ai.generate", AsyncMock(return_value=self.pack)) as model:
            result = await study_pack(self.user, self.task, "groq")
            self.assertEqual(result, {"task_id": self.task})
            self.assertEqual(model.call_args.args[1], "groq")
            self.assertEqual(model.call_args.args[4]["supplementary_sources"], [chunk])
            with db(write=True) as c:
                c.execute("DELETE FROM cloud_grants WHERE user_id=?", (self.user,))
            self.assertEqual(
                (await study_pack(self.user, self.task, "groq"))["status"], "already_ready"
            )
            self.assertEqual(model.await_count, 1)
