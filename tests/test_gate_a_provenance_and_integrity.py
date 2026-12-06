"""Gate A end-to-end verification tests (F01–F07, F12) for privacy, provenance, and data integrity.

Runs completely offline under KNOWLY_OFFLINE=1 without external API or messenger calls.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.continuation import reserve as reserve_continuation
from app.db import db, revision
from app.documents import original, store_original
from app.followup_engine import (
    build_evening_digest,
    followup_alerts_due,
    handle_followup_callback,
    tick_followups,
)
from app.learning import due_fsrs_review_summary
from app.learning_linked import LINKED_PROMPT, UNAVAILABLE, question_hash
from app.models import Drill, StudyPack, Task
from app.proactive_agent import (
    build_morning_briefing,
    deadline_alerts_due,
    primary_destination,
    tick_proactive,
)
from app.provenance import (
    Reader,
    add_origins,
    allowed,
    document_agent_origins,
    document_origin,
    origins_for,
)
from app.security import encrypt
from app.service import add_task, set_status
from app.session_context import clear_session_cache, record_uploaded_file
from app.study_notes import generate_study_notes
from app.sync import PROTOCOL, apply_remote_policy
from app.sync import run as sync_run
from app.watch import tick as watch_tick
from app.worker import dispatch, rebuild_plan


class TestGateAProvenanceAndIntegrity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.user = str(uuid4())
        self.remote_user = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/gate_a.db",
                "KNOWLY_FILE_ROOT": self.tmp.name + "/files",
                "KNOWLY_STORAGE": "local",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "hybrid",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_OFFLINE": "1",
                "KNOWLY_PROACTIVE": "1",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "KNOWLY_SYNC_URL": "https://sync.example",
            },
            clear=False,
        )
        self.env.start()
        clear_session_cache()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(b"gate_a_tok").hexdigest()),
            )
            c.execute("INSERT INTO sync_settings VALUES(?,?,?,0)", (self.user, 1, self.remote_user))

    def tearDown(self):
        clear_session_cache()
        self.env.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    def _create_document(self, c, name="notes.txt", text="Алгебра: решить №1-3.", ai_allowed=1):
        doc_id = str(uuid4())
        c.execute(
            "INSERT INTO documents VALUES(?,?,?,?,?,?)",
            (doc_id, self.user, name, "txt", "{}", text),
        )
        c.execute(
            "INSERT INTO document_policy VALUES(?,?,?,NULL,NULL)",
            (self.user, doc_id, ai_allowed),
        )
        return doc_id

    def _create_telegram_source(self, c, channels=None, agent_channels=None, enabled=1):
        source_id = str(uuid4())
        creds = encrypt(json.dumps({"bot_token": "test-bot-token", "webhook_secret": "sec"}))
        ch_json = json.dumps(channels or ["77"])
        ag_json = json.dumps(agent_channels if agent_channels is not None else ["77"])
        c.execute(
            "INSERT INTO sources(id, user_id, platform, channels) VALUES(?,?,?,?)",
            (source_id, self.user, "telegram", ch_json),
        )
        c.execute(
            "INSERT INTO source_secrets(source_id, user_id, ciphertext) VALUES(?,?,?)",
            (source_id, self.user, creds),
        )
        c.execute(
            "INSERT INTO source_options(source_id, user_id, agent_channels, enabled) VALUES(?,?,?,?)",
            (source_id, self.user, ag_json, enabled),
        )
        return source_id

    def _insert_message(
        self,
        c,
        source_id,
        *,
        external_id="ext-1",
        channel_id="77",
        event_id="100",
        occurred_at="2030-01-01T10:00:00+00:00",
        text="Решить №1-5 по физике до 2030-01-10, 45 минут.",
        mode="source",
    ):
        msg_id = str(uuid4())
        c.execute(
            "INSERT INTO messages(id, user_id, source_id, event_id, text) VALUES(?,?,?,?,?)",
            (msg_id, self.user, source_id, event_id, text),
        )
        c.execute(
            "INSERT INTO message_details(message_id, user_id, channel_id, external_id, occurred_at, mode) VALUES(?,?,?,?,?,?)",
            (msg_id, self.user, channel_id, external_id, occurred_at, mode),
        )
        return msg_id

    async def test_f01_reader_union_and_continuation_parent_origin_inheritance(self):
        with db(write=True) as c:
            doc_id = self._create_document(c, text="Физика: задача №7 к 2030-02-01, 30 минут.")
            child_doc_id = self._create_document(
                c, name="derived.txt", text="Производный конспект по задаче №7."
            )
            add_origins(c, self.user, "document", child_doc_id, [document_origin(doc_id)])
            source_id = self._create_telegram_source(c)
            msg_id = self._insert_message(c, source_id)
            task_id = add_task(
                c,
                self.user,
                Task(
                    title="Задача из объединённых источников",
                    duration_minutes=30,
                    deadline="2030-02-01T18:00:00+00:00",
                    message_id=msg_id,
                ),
            )
            c.execute("INSERT INTO task_lineage VALUES(?,?,?)", (task_id, self.user, doc_id))

            reader = Reader(c, self.user)
            union_origins = reader.for_task(task_id)
            self.assertEqual(union_origins, origins_for(c, self.user, "task", task_id))
            self.assertTrue(reader.allowed(union_origins))

            child_origins = document_agent_origins(c, self.user, child_doc_id)
            self.assertIn(document_origin(doc_id), child_origins)
            self.assertIn(document_origin(child_doc_id), child_origins)

            # Continuation works while parent is allowed
            lease = reserve_continuation(
                c, self.user, child_doc_id, "Производный конспект по задаче №7.", "req-cont-1"
            )
            self.assertEqual(lease["status"], "leased")

            # Revoke parent document -> Reader and continuation both fail closed
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (doc_id,))
            revoked_reader = Reader(c, self.user)
            self.assertFalse(revoked_reader.allowed(revoked_reader.for_task(task_id)))
            with self.assertRaises(HTTPException) as caught:
                reserve_continuation(
                    c, self.user, child_doc_id, "Производный конспект по задаче №7.", "req-cont-2"
                )
            self.assertEqual(caught.exception.status_code, 403)

    async def test_f01_study_notes_manage_tasks_socratic_and_external_export_gates(self):
        from app.agentic_engine import ManageTasksTool
        from app.brain_orchestrator import apply_staged_proposal

        with db(write=True) as c:
            doc_id = self._create_document(c, text="Закрытый конспект")
            task_id = add_task(
                c,
                self.user,
                Task(
                    title="PRIVATE_TASK_MARKER_F01",
                    duration_minutes=40,
                    deadline="2030-02-05T18:00:00+00:00",
                ),
            )
            add_origins(c, self.user, "task", task_id, [document_origin(doc_id)])

            # Study notes created for task inherit its origins onto created note document
            note = generate_study_notes(
                c, self.user, "Закон Ома", subject="Физика", task_id=task_id
            )
            note_origins = origins_for(c, self.user, "document", note["document_id"])
            self.assertIn(document_origin(doc_id), note_origins)

            # Revoke parent doc -> note inherits block, followup Socratic refuses without LLM
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (doc_id,))
            with patch("app.socratic_tutor.handle_socratic_turn") as mock_socratic:
                msg_text, _ = handle_followup_callback(c, self.user, f"fp:socratic:{task_id}")
                mock_socratic.assert_not_called()
            self.assertIn("отозван", msg_text.lower())

            # external_export fails closed when doc_id is empty OR parent origin is revoked
            from app.agentic_engine import _save_staged_proposal

            _save_staged_proposal(
                "prop-empty-doc",
                {
                    "kind": "external_export",
                    "user_id": self.user,
                    "doc_id": "",
                    "target": "google",
                    "title": "X",
                },
            )
            _save_staged_proposal(
                "prop-revoked-parent",
                {
                    "kind": "external_export",
                    "user_id": self.user,
                    "doc_id": note["document_id"],
                    "target": "google",
                    "title": "X",
                },
            )
            self.assertIsNone(apply_staged_proposal(c, self.user, "prop-empty-doc"))
            self.assertIsNone(apply_staged_proposal(c, self.user, "prop-revoked-parent"))

        # ManageTasksTool excludes revoked task from LLM tool observations
        res = await ManageTasksTool().execute({"operation": "list"}, user_id=self.user)
        self.assertNotIn("PRIVATE_TASK_MARKER_F01", res.output)
        self.assertEqual(res.metadata["count"], 0)

    async def test_f02_agentic_tool_filters_revoked_recent_uploads(self):
        from app.agentic_engine import GenerateStudyArtifactTool

        secret_file = Path(self.tmp.name) / "secret_upload.txt"
        secret_file.write_text("PRIVATE_SECRET_MARKER_F02", encoding="utf-8")

        with db(write=True) as c:
            doc_id = self._create_document(c, name="secret_upload.txt", ai_allowed=0)

        record_uploaded_file(
            self.user,
            filename="secret_upload.txt",
            doc_id=doc_id,
            ext="txt",
            path=str(secret_file),
            preview_text="PRIVATE_SECRET_MARKER_F02",
        )

        captured_meta = {}

        def fake_export_docx(meta, png_img=None):
            captured_meta.update(meta)
            return b"PK\x03\x04mock-docx"

        with patch("app.document_export.export_docx", side_effect=fake_export_docx):
            res = await GenerateStudyArtifactTool().execute(
                {"topic": "Механика", "format": "docx", "subject": "Физика"},
                user_id=self.user,
            )

        self.assertIsNotNone(res.file_bytes)
        self.assertNotIn("PRIVATE_SECRET_MARKER_F02", json.dumps(captured_meta, ensure_ascii=False))

    def test_f03_sync_tombstones_deleted_task_and_resource(self):
        from app.study_station import load as load_station

        task_id = str(uuid4())
        res_id = str(uuid4())
        pack = StudyPack(
            title="Конспект",
            summary="Конспект",
            slides=[{"title": "Слайд", "bullets": ["Пункт"]}],
            drills=[
                Drill(
                    id="q1",
                    question="Вопрос?",
                    options=["A", "B"],
                    answer_index=0,
                    explanation="Пояснение",
                )
            ],
        )
        with db(write=True) as c:
            doc_id = self._create_document(c, name="src.txt", ai_allowed=1)
            t_for_res = add_task(
                c,
                self.user,
                Task(
                    title="Учебная задача",
                    duration_minutes=20,
                    deadline="2030-02-01T18:00:00+00:00",
                ),
            )
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (res_id, self.user, t_for_res, pack.model_dump_json()),
            )
            add_origins(c, self.user, "resource", res_id, [document_origin(doc_id)])

            apply_remote_policy(
                c,
                self.user,
                {
                    "entity_type": "task",
                    "entity_id": task_id,
                    "version": 2,
                    "seq": 5,
                    "deleted": True,
                    "payload": {},
                },
            )
            apply_remote_policy(
                c,
                self.user,
                {
                    "entity_type": "resource",
                    "entity_id": t_for_res,
                    "version": 2,
                    "seq": 6,
                    "deleted": True,
                    "payload": {"id": res_id},
                },
            )
            self.assertFalse(
                allowed(c, self.user, [{"kind": "user", "id": task_id, "scope": "source"}])
            )
            with self.assertRaises(HTTPException) as caught:
                load_station(c, self.user, t_for_res, res_id)
            self.assertEqual(caught.exception.status_code, 409)
            tombstones = {
                (r["origin_kind"], r["origin_id"])
                for r in c.execute(
                    "SELECT origin_kind, origin_id FROM origin_tombstones WHERE user_id=?",
                    (self.user,),
                ).fetchall()
            }
            self.assertIn(("user", task_id), tombstones)
            self.assertIn(("resource", res_id), tombstones)

    async def test_f04_f05_sync_prunes_stale_inbox_and_enqueues_durable_delete_original(self):
        doc_id = str(uuid4())
        stale_doc = str(uuid4())
        gen_v1 = str(uuid4())
        await store_original(self.user, doc_id, "txt", b"original v1", generation=gen_v1)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (doc_id, self.user, "d.txt", "txt", "{}", "v1"),
            )
            c.execute("INSERT INTO document_policy VALUES(?,?,1,NULL,NULL)", (self.user, doc_id))
            c.execute(
                "INSERT INTO document_originals(user_id,document_id,generation,kind) VALUES(?,?,?,?) "
                "ON CONFLICT(user_id,document_id) DO UPDATE SET generation=excluded.generation,kind=excluded.kind",
                (self.user, doc_id, gen_v1, "txt"),
            )
            c.execute(
                "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,0)",
                (
                    self.user,
                    "document",
                    doc_id,
                    1,
                    1,
                    json.dumps({"name": "d.txt", "kind": "txt", "text": "v1", "ai_allowed": True}),
                ),
            )
            # Pre-seed stale inbox item where known version (2) already supersedes inbox version (1)
            c.execute(
                "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,0)",
                (
                    self.user,
                    "document",
                    stale_doc,
                    2,
                    2,
                    json.dumps(
                        {"name": "newer.txt", "kind": "txt", "text": "v2", "ai_allowed": True}
                    ),
                ),
            )
            c.execute(
                "INSERT INTO sync_inbox VALUES(?,?,?,?)",
                (
                    self.user,
                    "document",
                    stale_doc,
                    json.dumps(
                        {
                            "entity_type": "document",
                            "entity_id": stale_doc,
                            "version": 1,
                            "seq": 1,
                            "deleted": False,
                            "payload": {
                                "name": "stale.txt",
                                "kind": "txt",
                                "text": "v1",
                                "ai_allowed": True,
                                "provenance": {
                                    "version": 1,
                                    "policy_revision": 1,
                                    "origins": [
                                        {
                                            "kind": "document",
                                            "id": stale_doc,
                                            "scope": "source",
                                            "allowed": True,
                                        }
                                    ],
                                    "policies": [
                                        {
                                            "kind": "document",
                                            "id": stale_doc,
                                            "scope": "agent",
                                            "allowed": True,
                                        }
                                    ],
                                },
                            },
                        }
                    ),
                ),
            )

        owner = self

        class Remote(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                if request.url.path == "/api/sync/identity":
                    return httpx.Response(
                        200, json={"user_id": owner.remote_user, "protocol": PROTOCOL}
                    )
                if request.url.path == "/api/sync/pull":
                    return httpx.Response(
                        200,
                        json={
                            "items": [
                                {
                                    "entity_type": "document",
                                    "entity_id": doc_id,
                                    "version": 2,
                                    "seq": 3,
                                    "deleted": False,
                                    "payload": {
                                        "name": "d.txt",
                                        "kind": "txt",
                                        "text": "v2",
                                        "preview": {},
                                        "ai_allowed": True,
                                        "provenance": {
                                            "version": 1,
                                            "policy_revision": 3,
                                            "origins": [
                                                {
                                                    "kind": "document",
                                                    "id": doc_id,
                                                    "scope": "source",
                                                    "allowed": True,
                                                }
                                            ],
                                            "policies": [
                                                {
                                                    "kind": "document",
                                                    "id": doc_id,
                                                    "scope": "agent",
                                                    "allowed": True,
                                                }
                                            ],
                                        },
                                    },
                                }
                            ],
                            "next_cursor": 3,
                            "has_more": False,
                        },
                    )
                if request.url.path.endswith("/download"):
                    return httpx.Response(200, content=b"original v2")
                raise AssertionError(str(request.url))

        with patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}):
            await sync_run(self.user, "tok", Remote())

        self.assertEqual(await original(self.user, doc_id, "txt"), b"original v2")
        self.assertEqual(len(list(Path(self.tmp.name + "/files").rglob("original-*"))), 1)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM sync_inbox WHERE user_id=? AND entity_id=?",
                    (self.user, stale_doc),
                ).fetchone()
            )
            cleanup_job = c.execute(
                "SELECT status, dedupe_key FROM jobs WHERE user_id=? AND kind='delete_original' AND dedupe_key=?",
                (self.user, f"delete-original:{doc_id}:{gen_v1}"),
            ).fetchone()
            self.assertIsNotNone(cleanup_job)
            self.assertEqual(cleanup_job["dedupe_key"], f"delete-original:{doc_id}:{gen_v1}")
            self.assertEqual(cleanup_job["status"], "completed")

    def test_f06_historical_plan_snapshot_remains_immutable(self):
        with db(write=True) as c:
            c.execute("INSERT INTO schedules VALUES(?,?,?)", (self.user, "UTC", "{}"))
            rev = revision(c, self.user)
            past_id, today_id = str(uuid4()), str(uuid4())
            past_content = json.dumps(
                {"engine_version": 2, "timezone": "UTC", "items": [{"title": "Yesterday"}]}
            )
            today_content = json.dumps(
                {"engine_version": 2, "timezone": "UTC", "items": [{"title": "Today"}]}
            )
            c.execute(
                "INSERT INTO plans VALUES(?,?,?,?,?,?)",
                (past_id, self.user, "2030-01-07", 1, rev - 1, past_content),
            )
            c.execute(
                "INSERT INTO plans VALUES(?,?,?,?,?,?)",
                (today_id, self.user, "2030-01-08", 1, rev - 1, today_content),
            )
            before_past = dict(c.execute("SELECT * FROM plans WHERE id=?", (past_id,)).fetchone())

        with patch("app.watch.datetime") as clock:
            clock.now.return_value = datetime(2030, 1, 8, 9, 0, tzinfo=timezone.utc)
            watch_tick()
            res = rebuild_plan(self.user, {"plan_id": past_id})

        self.assertEqual(res["status"], "historical")
        with db(read_only=True) as c:
            self.assertEqual(
                dict(c.execute("SELECT * FROM plans WHERE id=?", (past_id,)).fetchone()),
                before_past,
            )
            replan_ids = [
                json.loads(r["payload"])["plan_id"]
                for r in c.execute(
                    "SELECT payload FROM jobs WHERE user_id=? AND kind='replan'", (self.user,)
                ).fetchall()
            ]
            self.assertEqual(replan_ids, [today_id])

    def test_f07_multitask_source_revision_supersedes_all_linked_tasks(self):
        with db(write=True) as c:
            source_id = self._create_telegram_source(c)
            msg1 = self._insert_message(
                c,
                source_id,
                external_id="assign-7",
                event_id="10",
                occurred_at="2030-01-01T10:00:00+00:00",
            )
            t1 = add_task(
                c,
                self.user,
                Task(
                    title="Часть 1",
                    duration_minutes=20,
                    deadline="2030-01-10T18:00:00+00:00",
                    message_id=msg1,
                ),
            )
            t2 = add_task(
                c,
                self.user,
                Task(
                    title="Часть 2",
                    duration_minutes=20,
                    deadline="2030-01-10T18:00:00+00:00",
                    message_id=None,
                ),
            )
            t3_done = add_task(
                c,
                self.user,
                Task(
                    title="Часть 3 (готова)",
                    duration_minutes=20,
                    deadline="2030-01-10T18:00:00+00:00",
                    message_id=None,
                ),
            )
            msg_origin = [{"kind": "message", "id": msg1, "scope": "source"}]
            add_origins(c, self.user, "task", t2, msg_origin)
            add_origins(c, self.user, "task", t3_done, msg_origin)
            set_status(c, self.user, t1, "scheduled")
            set_status(c, self.user, t2, "scheduled")
            set_status(c, self.user, t3_done, "completed")

            # Sibling confirmation on the SAME msg1 must NOT cancel t1
            st1 = c.execute("SELECT status FROM task_details WHERE task_id=?", (t1,)).fetchone()[
                "status"
            ]
            self.assertEqual(st1, "scheduled")

            # Confirm newer revision msg2 -> cancels both t1 and t2, keeps completed t3_done
            msg2 = self._insert_message(
                c,
                source_id,
                external_id="assign-7",
                event_id="11",
                occurred_at="2030-01-01T10:01:00+00:00",
            )
            t_new = add_task(
                c,
                self.user,
                Task(
                    title="Обновлённая задача",
                    duration_minutes=30,
                    deadline="2030-01-11T18:00:00+00:00",
                    message_id=msg2,
                ),
            )
            set_status(c, self.user, t_new, "scheduled")

            statuses = {
                tid: c.execute(
                    "SELECT status FROM task_details WHERE task_id=?", (tid,)
                ).fetchone()["status"]
                for tid in (t1, t2, t3_done, t_new)
            }
            self.assertEqual(statuses[t1], "cancelled")
            self.assertEqual(statuses[t2], "cancelled")
            self.assertEqual(statuses[t3_done], "completed")
            self.assertEqual(statuses[t_new], "scheduled")

    async def test_f12_outbound_policy_proactive_followup_and_linked_fsrs_gates(self):
        tz = ZoneInfo("Asia/Qyzylorda")
        now_morning = datetime(2030, 1, 8, 9, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()
        now_evening = datetime(2030, 1, 8, 20, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()
        due_soon_iso = datetime(2030, 1, 8, 10, 0, tzinfo=tz).isoformat()
        past_dl_iso = datetime(2030, 1, 8, 19, 0, tzinfo=tz).isoformat()

        with db(write=True) as c:
            # 1. primary_destination rejects channel missing from sources.channels
            bad_src = self._create_telegram_source(
                c, channels=["allowed-only"], agent_channels=["not-in-source"]
            )
            self.assertEqual(primary_destination(c, self.user), (None, None))
            c.execute("UPDATE sources SET channels=? WHERE id=?", (json.dumps(["77"]), bad_src))
            c.execute(
                "UPDATE source_options SET agent_channels=? WHERE source_id=?",
                (json.dumps(["77"]), bad_src),
            )
            self.assertEqual(primary_destination(c, self.user), (bad_src, "77"))
            c.execute("INSERT INTO schedules VALUES(?,?,?)", (self.user, "Asia/Qyzylorda", "{}"))

            # 2. Create 2 tasks: one from allowed doc, one from revoked doc
            allowed_doc = self._create_document(c, name="allowed.txt", ai_allowed=1)
            revoked_doc = self._create_document(c, name="secret.txt", ai_allowed=0)

            t_ok = add_task(
                c,
                self.user,
                Task(title="OPEN_PROACTIVE_TASK", duration_minutes=30, deadline=due_soon_iso),
            )
            add_origins(c, self.user, "task", t_ok, [document_origin(allowed_doc)])

            t_revoked = add_task(
                c,
                self.user,
                Task(title="SECRET_REVOKED_TASK", duration_minutes=30, deadline=due_soon_iso),
            )
            add_origins(c, self.user, "task", t_revoked, [document_origin(revoked_doc)])

            t_past_revoked = add_task(
                c,
                self.user,
                Task(title="SECRET_PAST_FOLLOWUP", duration_minutes=30, deadline=past_dl_iso),
            )
            add_origins(c, self.user, "task", t_past_revoked, [document_origin(revoked_doc)])

            # 3. Linked FSRS card backed by revoked_doc must NOT appear in due_fsrs_review_summary
            sub_id, top_id, card_id, res_id = str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4())
            c.execute(
                "INSERT INTO learning_subjects VALUES(?,?,?,?,?,?)",
                (sub_id, self.user, "Секретный предмет", "секретный предмет", 1, now_morning),
            )
            c.execute(
                "INSERT INTO learning_topics VALUES(?,?,?,?,?,?,?)",
                (top_id, self.user, sub_id, "Секретная тема", "секретная тема", 1, now_morning),
            )
            pack = StudyPack(
                title="Конспект",
                summary="Конспект",
                slides=[{"title": "Слайд", "bullets": ["Пункт"]}],
                drills=[
                    Drill(
                        id="q1",
                        question="Вопрос?",
                        options=["A", "B"],
                        answer_index=0,
                        explanation="Пояснение",
                    )
                ],
            )
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (res_id, self.user, t_revoked, pack.model_dump_json()),
            )
            add_origins(c, self.user, "resource", res_id, [document_origin(revoked_doc)])
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                (
                    card_id,
                    self.user,
                    top_id,
                    "mistake",
                    LINKED_PROMPT,
                    UNAVAILABLE,
                    "",
                    now_morning - 10,
                    now_morning - 5,
                ),
            )
            c.execute(
                "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                (self.user, card_id, t_revoked, res_id, question_hash("q1")),
            )

            self.assertIsNone(due_fsrs_review_summary(c, self.user, now_ts=now_morning))

            briefing = build_morning_briefing(c, self.user, now=now_morning)
            self.assertIn("OPEN_PROACTIVE_TASK", briefing["text"])
            self.assertNotIn("SECRET_REVOKED_TASK", briefing["text"])
            self.assertIn(document_origin(allowed_doc), briefing["context_origins"])

            alerts = deadline_alerts_due(c, self.user, now=now_morning, horizon_hours=2)
            self.assertEqual([a["id"] for a in alerts], [t_ok])

            with patch("app.followup_engine.in_quiet", return_value=False):
                self.assertEqual(followup_alerts_due(c, self.user, now=now_evening), [])
            digest = build_evening_digest(c, self.user, now=now_evening)
            self.assertIn("OPEN_PROACTIVE_TASK", digest["text"])
            self.assertNotIn("SECRET_REVOKED_TASK", digest["text"])
            self.assertNotIn("Секретная тема", digest["text"])

            # 4. Enqueue proactive reply with context_origins, then revoke before dispatch -> discarded!
            enq = tick_proactive(c, now=now_morning)
            self.assertGreaterEqual(enq, 1)
            tick_followups(c, now=now_evening)
            job = dict(
                c.execute(
                    "SELECT * FROM jobs WHERE user_id=? AND dedupe_key=?",
                    (self.user, f"proactive-deadline:{t_ok}:2030-01-08"),
                ).fetchone()
            )
            payload = json.loads(job["payload"])
            self.assertIn(document_origin(allowed_doc), payload["context_origins"])
            self.assertEqual(payload["context_origins"], origins_for(c, self.user, "task", t_ok))
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (allowed_doc,))

        with (
            patch.dict(os.environ, {"KNOWLY_MODE": "cloud", "KNOWLY_OFFLINE": "0"}),
            patch("app.connectors.send_reply", AsyncMock()) as mock_send,
        ):
            res = await dispatch(job)
        self.assertEqual(res["status"], "discarded")
        mock_send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
