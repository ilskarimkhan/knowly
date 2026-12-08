"""Tests for pre-pilot multimodal chat extraction, cross-chat duplicate merging,
managed public class notes (`Zero Cross-Origin Leakage`), and zero-PII pilot funnel telemetry.

Runs strictly offline under KNOWLY_OFFLINE=1 without external API or network calls.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import sqlite3
import tempfile
import unittest
import urllib.parse
from contextlib import closing
from datetime import datetime
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from cryptography.fernet import Fernet
from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.brain_orchestrator import apply_staged_proposal, reject_staged_proposal
from app.chat_access_control import (
    add_chat_public_note,
    approve_reply_draft,
    aprocess_incoming_chat_attachment,
    delete_chat_public_note,
    list_chat_public_notes,
    process_incoming_chat_message,
    reject_reply_draft,
    set_chat_permission,
)
from app.db import db
from app.main import app
from app.models import Task
from app.pilot_telemetry import FUNNEL_METRICS, pilot_funnel_snapshot
from app.privacy import erase_account, request_erasure
from app.provenance import allowed as provenance_allowed
from app.provenance import origins_for, retire_origin
from app.service import add_task
from app.telegram_chat_controls import (
    handle_chat_control_callback,
    handle_pending_draft_edit_text,
    handle_pending_public_note_text,
)

TZ_ALMATY = ZoneInfo("Asia/Almaty")
REF_DT = datetime(2026, 11, 10, 12, 0, tzinfo=TZ_ALMATY)


def _make_docx_bytes(lines: list[str]) -> bytes:
    doc = DocxDocument()
    for line in lines:
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_pdf_bytes(text: str) -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica", 12)
    c.drawString(72, 720, text)
    c.save()
    return buf.getvalue()


def _miniapp_init_data(bot_token: str, tg_user_id: int) -> str:
    user_json = json.dumps({"id": tg_user_id, "first_name": "Pilot"}, separators=(",", ":"))
    fields = {"auth_date": str(int(datetime.now(TZ_ALMATY).timestamp())), "user": user_json}
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret_key, data_check.encode(), hashlib.sha256).hexdigest()
    return urllib.parse.urlencode(fields)


class TestPilotMultimodalChats(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = os.path.join(self.tmp.name, "pilot_multimodal.db")
        self.user = str(uuid4())
        self.tg_uid = 77001122
        self.tg_channel = str(self.tg_uid)
        self.token = f"tok-{uuid4()}"
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.db_path,
                "KNOWLY_FILE_ROOT": os.path.join(self.tmp.name, "files"),
                "KNOWLY_STORAGE": "local",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "hybrid",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_OFFLINE": "1",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=False,
        )
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.token.encode()).hexdigest()),
            )

    def tearDown(self):
        self.env.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    async def test_multimodal_attachments_permitted_and_hard_drop_when_off(self):
        # 1. Unknown / `off` chat MUST discard attachment BEFORE downloading bytes or running extractors
        fetch_calls = 0

        async def fail_if_called_fetch() -> bytes:
            nonlocal fetch_calls
            fetch_calls += 1
            return b"should-never-download"

        off_res = await aprocess_incoming_chat_attachment(
            user_id=self.user,
            chat_id="-1008100",
            attachment_kind="photo",
            fetch_bytes=fail_if_called_fetch,
            chat_title="Закрытый чат",
            owner_chat_id=self.user,
            reference_datetime=REF_DT,
        )
        self.assertEqual(off_res.status, "discovered_off")
        self.assertEqual(off_res.chat_mode, "off")
        self.assertEqual(fetch_calls, 0)

        off_res_2 = await aprocess_incoming_chat_attachment(
            user_id=self.user,
            chat_id="-1008100",
            attachment_kind="voice",
            fetch_bytes=fail_if_called_fetch,
            reference_datetime=REF_DT,
        )
        self.assertEqual(off_res_2.status, "ignored_off")
        self.assertEqual(fetch_calls, 0)

        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT COUNT(*) FROM brain_proposals WHERE user_id=?", (self.user,)
                ).fetchone()[0],
                0,
            )

        # 2. Switch chat to `read_only` -> process photo (Vision hook), real DOCX, real PDF, and voice (STT hook)
        set_chat_permission(
            self.user,
            "-1008100",
            chat_mode="read_only",
            chat_title="Физика 10Б",
            owner_chat_id=self.user,
        )

        photo_res = await aprocess_incoming_chat_attachment(
            user_id=self.user,
            chat_id="-1008100",
            attachment_kind="photo",
            content_bytes=b"\xff\xd8\xff\xe0fake-jpeg",
            mime_type="image/jpeg",
            external_message_id="att-photo-1",
            reference_datetime=REF_DT,
            vision_extractor=lambda _b, _m: (
                "Домашнее задание по физике №7 сдать до 15 ноября 19:00"
            ),
        )
        self.assertEqual(photo_res.status, "processed_read_only")
        self.assertEqual(len(photo_res.extracted_proposals), 1)
        p_prop = photo_res.extracted_proposals[0]
        self.assertEqual(p_prop["context_origins"][0]["id"], photo_res.stored_message_id)

        docx_bytes = _make_docx_bytes(["Практикум по химии: сдать отчёт до 16 ноября 20:00"])
        docx_res = await aprocess_incoming_chat_attachment(
            user_id=self.user,
            chat_id="-1008100",
            attachment_kind="document",
            content_bytes=docx_bytes,
            filename="chemistry_tasks.docx",
            external_message_id="att-docx-1",
            reference_datetime=REF_DT,
        )
        self.assertEqual(docx_res.status, "processed_read_only")
        self.assertEqual(len(docx_res.extracted_proposals), 1)
        self.assertIn("химии", docx_res.extracted_proposals[0]["title"].lower())

        pdf_bytes = _make_pdf_bytes("Submit Math Essay by 2026-11-18 17:00")
        pdf_res = await aprocess_incoming_chat_attachment(
            user_id=self.user,
            chat_id="-1008100",
            attachment_kind="document",
            content_bytes=pdf_bytes,
            filename="math_schedule.pdf",
            mime_type="application/pdf",
            external_message_id="att-pdf-1",
            reference_datetime=REF_DT,
        )
        self.assertEqual(pdf_res.status, "processed_read_only")
        self.assertEqual(len(pdf_res.extracted_proposals), 1)

        voice_res = await aprocess_incoming_chat_attachment(
            user_id=self.user,
            chat_id="-1008100",
            attachment_kind="voice",
            content_bytes=b"OggS-fake-voice",
            external_message_id="att-voice-1",
            reference_datetime=REF_DT,
            stt_extractor=lambda _b: "Реферат по истории подготовить до 19 ноября 15:00",
        )
        self.assertEqual(voice_res.status, "processed_read_only")
        self.assertEqual(len(voice_res.extracted_proposals), 1)

        with db(read_only=True) as c:
            prop_id = voice_res.extracted_proposals[0]["id"]
            stored_orig = origins_for(c, self.user, "proposal", prop_id)
            self.assertEqual(len(stored_orig), 1)
            self.assertEqual(stored_orig[0]["id"], voice_res.stored_message_id)
            snap = pilot_funnel_snapshot(c, self.user)
            self.assertEqual(snap["counters"]["chat_attachments_processed"], 4)
            self.assertEqual(snap["counters"]["chat_candidates_extracted"], 4)

    async def test_cross_chat_duplicate_merging_preserves_many_to_many_origins(self):
        set_chat_permission(
            self.user, "-100901", chat_mode="read_only", chat_title="Общий чат курса"
        )
        set_chat_permission(self.user, "-100902", chat_mode="read_only", chat_title="Подгруппа 1")
        set_chat_permission(self.user, "-100903", chat_mode="read_only", chat_title="Чат старосты")

        r1 = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100901",
            text="Сдать лабораторную работу №3 по физике до 14 ноября 18:00",
            sender_name="Преподаватель",
            external_message_id="dup-1",
            reference_datetime=REF_DT,
        )
        self.assertEqual(len(r1.extracted_proposals), 1)
        prop_id = r1.extracted_proposals[0]["id"]
        msg_1 = r1.stored_message_id

        # Second chat posts the same assignment phrased slightly differently
        r2 = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100902",
            text="Напоминание: лаба 3 по физике дедлайн 14 ноября в 18:00",
            sender_name="Ассистент",
            external_message_id="dup-2",
            reference_datetime=REF_DT,
        )
        self.assertEqual(r2.extracted_proposals, [])
        self.assertEqual(len(r2.merged_duplicates), 1)
        self.assertEqual(r2.merged_duplicates[0]["merged_into"], "proposal")
        self.assertEqual(r2.merged_duplicates[0]["proposal_id"], prop_id)
        self.assertEqual(r2.merged_duplicates[0]["source_count"], 2)
        msg_2 = r2.stored_message_id

        with db(write=True) as c:
            pending_count = c.execute(
                "SELECT COUNT(*) FROM brain_proposals WHERE user_id=? AND status='pending'",
                (self.user,),
            ).fetchone()[0]
            self.assertEqual(pending_count, 1)
            prop_origins = origins_for(c, self.user, "proposal", prop_id)
            self.assertEqual({o["id"] for o in prop_origins}, {msg_1, msg_2})

            applied = apply_staged_proposal(c, self.user, prop_id, timezone_name="Asia/Almaty")
            self.assertIsNotNone(applied)
            task_id = applied["task_id"]
            task_origins = origins_for(c, self.user, "task", task_id)
            msg_origin_ids = {o["id"] for o in task_origins if o["kind"] == "message"}
            self.assertEqual(msg_origin_ids, {msg_1, msg_2})
            self.assertTrue(provenance_allowed(c, self.user, task_origins))

        # Third chat mentions the same task after it is already confirmed -> attaches origin to task
        r3 = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100903",
            text="Напоминаю про лабу 3 по физике 14.11 до 18:00",
            sender_name="Староста",
            external_message_id="dup-3",
            reference_datetime=REF_DT,
        )
        self.assertEqual(r3.extracted_proposals, [])
        self.assertEqual(len(r3.merged_duplicates), 1)
        self.assertEqual(r3.merged_duplicates[0]["merged_into"], "task")
        self.assertEqual(r3.merged_duplicates[0]["task_id"], task_id)
        msg_3 = r3.stored_message_id

        with db(write=True) as c:
            task_origins_after = origins_for(c, self.user, "task", task_id)
            msg_origin_ids_after = {o["id"] for o in task_origins_after if o["kind"] == "message"}
            self.assertEqual(msg_origin_ids_after, {msg_1, msg_2, msg_3})
            # Gate A tombstone on one contributing message blocks stale derived task reuse
            retire_origin(c, self.user, "message", msg_2)
            self.assertFalse(
                provenance_allowed(c, self.user, origins_for(c, self.user, "task", task_id))
            )

    async def test_public_class_notes_isolated_per_chat_and_zero_cross_origin_leakage(self):
        # Private user task (must NEVER leak into group chat replies)
        with db(write=True) as c:
            add_task(
                c,
                self.user,
                Task(
                    title="Секретный личный визит к врачу",
                    duration_minutes=45,
                    deadline="2026-11-15T16:00:00+05:00",
                    subject="Личное",
                ),
            )

        chat_a_perm = set_chat_permission(
            self.user,
            "-100711",
            chat_mode="draft_approve",
            reply_scope="schedule_and_tasks",
            allow_public_notes=False,
            chat_title="Алгебра 11А",
            owner_chat_id=self.user,
        )
        set_chat_permission(
            self.user,
            "-100722",
            chat_mode="draft_approve",
            reply_scope="schedule_and_tasks",
            allow_public_notes=True,
            chat_title="Химия 11Б",
            owner_chat_id=self.user,
        )

        # Add a note strictly scoped to Chat A, and a different note scoped to Chat B
        note_a = add_chat_public_note(
            self.user,
            "Расписание звонков",
            "Пара по алгебре начинается в 08:30 в аудитории 402.",
            chat_id="-100711",
        )
        add_chat_public_note(
            self.user,
            "Аудитория химии",
            "Лаборатория химии проходит в кабинете 999.",
            chat_id="-100722",
        )

        # 1. With allow_public_notes=False on Chat A, public note must NOT be used
        res_disabled = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100711",
            text="Во сколько начинается пара по алгебре и какая аудитория?",
            sender_name="Ученик",
            external_message_id="q-disabled",
            reference_datetime=REF_DT,
        )
        self.assertEqual(res_disabled.status, "processed_no_reply")
        self.assertIsNone(res_disabled.reply_draft)

        # 2. Toggle public notes ON via Telegram callback and verify draft uses Chat A note ONLY
        toggle_cb = await handle_chat_control_callback(
            self.user, f"chats:pubtoggle:{chat_a_perm['id']}"
        )
        self.assertTrue(toggle_cb["chat"]["allow_public_notes"])

        res_enabled = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100711",
            text="Во сколько начинается пара по алгебре и где аудитория?",
            sender_name="Ученик",
            external_message_id="q-enabled",
            reference_datetime=REF_DT,
        )
        self.assertEqual(res_enabled.status, "draft_created")
        draft_txt = res_enabled.reply_draft["draft_text"]
        self.assertIn("402", draft_txt)
        self.assertNotIn("999", draft_txt)
        self.assertNotIn("врачу", draft_txt)

        # 3. Cross-chat note from Chat B must NEVER answer in Chat A
        res_cross = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100711",
            text="Где проходит лаборатория химии?",
            sender_name="Ученик",
            external_message_id="q-cross-note",
            reference_datetime=REF_DT,
        )
        self.assertEqual(res_cross.status, "processed_no_reply")

        # 4. Telegram add-note flow (`chats:pubadd:` + text), REST API, and deletion tombstone
        add_prompt = await handle_chat_control_callback(
            self.user, f"chats:pubadd:{chat_a_perm['id']}"
        )
        self.assertIn("Название: текст заметки", add_prompt["text"])
        added_dm = handle_pending_public_note_text(
            self.user, "Темы СОЧ: Логарифмы, тригонометрия и интегралы."
        )
        self.assertIsNotNone(added_dm)
        self.assertEqual(added_dm["note"]["chat_id"], "-100711")

        client = TestClient(app)
        headers = {"Authorization": f"Bearer {self.token}"}
        r_list = client.get("/api/chats/-100711/public-notes", headers=headers)
        self.assertEqual(r_list.status_code, 200, r_list.text)
        titles = {n["title"] for n in r_list.json()["notes"]}
        self.assertIn("Расписание звонков", titles)
        self.assertIn("Темы СОЧ", titles)
        self.assertNotIn("Аудитория химии", titles)

        r_post = client.post(
            "/api/chats/-100711/public-notes",
            headers=headers,
            json={"title": "Консультация", "content": "Консультация по пятницам в 15:00"},
        )
        self.assertEqual(r_post.status_code, 200, r_post.text)
        rest_note_id = r_post.json()["note"]["id"]

        r_del = client.delete(f"/api/chats/-100711/public-notes/{rest_note_id}", headers=headers)
        self.assertEqual(r_del.status_code, 200, r_del.text)
        self.assertTrue(r_del.json()["deleted"])

        # 5. Mini App public-notes endpoints
        source_id = str(uuid4())
        tg_bot_token = "99887766:MiniAppPilotBotToken1234567890"
        cipher = (
            Fernet(os.environ["KNOWLY_ENCRYPTION_KEY"].encode())
            .encrypt(json.dumps({"bot_token": tg_bot_token}).encode())
            .decode()
        )
        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (source_id, self.user, "telegram", json.dumps([self.tg_channel])),
            )
            c.execute("INSERT INTO source_secrets VALUES(?,?,?)", (source_id, self.user, cipher))
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)",
                (source_id, self.user, json.dumps([self.tg_channel])),
            )
        init_data = _miniapp_init_data(tg_bot_token, self.tg_uid)
        with patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as aclient:
                mr_add = await aclient.post(
                    f"/mini/{source_id}/chats/public-notes/add",
                    json={
                        "init_data": init_data,
                        "chat_id": "-100711",
                        "title": "Ссылка на зум",
                        "content": "Зум-комната алгебры открывается в 08:25",
                    },
                )
                self.assertEqual(mr_add.status_code, 200, mr_add.text)
                mini_note_id = mr_add.json()["note"]["id"]

                mr_list = await aclient.post(
                    f"/mini/{source_id}/chats/public-notes",
                    json={"init_data": init_data, "chat_id": "-100711"},
                )
                self.assertEqual(mr_list.status_code, 200, mr_list.text)
                self.assertIn("Ссылка на зум", {n["title"] for n in mr_list.json()["notes"]})

                mr_del = await aclient.post(
                    f"/mini/{source_id}/chats/public-notes/delete",
                    json={"init_data": init_data, "note_id": mini_note_id},
                )
                self.assertEqual(mr_del.status_code, 200, mr_del.text)

        # Tombstone check on deleted public note
        delete_chat_public_note(self.user, note_a["id"])
        remaining_titles = {
            n["title"] for n in list_chat_public_notes(self.user, chat_id="-100711")
        }
        self.assertNotIn("Расписание звонков", remaining_titles)

    async def test_pilot_funnel_telemetry_and_account_erasure(self):
        set_chat_permission(self.user, "-100951", chat_mode="draft_approve", chat_title="Биология")
        set_chat_permission(self.user, "-100952", chat_mode="read_only", chat_title="Подгруппа Б")

        # 2 extracted proposals + 1 merged cross-chat duplicate
        r_a = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100951",
            text="Лабораторная работа №2 по биологии сдать до 17 ноября 18:00",
            external_message_id="tf-1",
            reference_datetime=REF_DT,
        )
        process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100952",
            text="Напоминание: лаба 2 по биологии сдать до 17 ноября 18:00",
            external_message_id="tf-2",
            reference_datetime=REF_DT,
        )
        r_b = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100951",
            text="Реферат по генетике подготовить до 21 ноября 18:00",
            external_message_id="tf-3",
            reference_datetime=REF_DT,
        )
        with db(write=True) as c:
            apply_staged_proposal(c, self.user, r_a.extracted_proposals[0]["id"])
            reject_staged_proposal(c, self.user, r_b.extracted_proposals[0]["id"])

        # 2 reply drafts: 1 edited + approved, 1 rejected
        d1 = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100951",
            text="Когда сдать реферат по генетике?",
            external_message_id="tf-q1",
            reference_datetime=REF_DT,
        )
        d2 = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-100951",
            text="Когда сдать лабораторную №2 по биологии?",
            external_message_id="tf-q2",
            reference_datetime=REF_DT,
        )
        draft_edit_ctrl = await handle_chat_control_callback(
            self.user, f"chatdraft:edit:{d1.reply_draft['id']}"
        )
        self.assertIsNotNone(draft_edit_ctrl)
        handle_pending_draft_edit_text(self.user, "Реферат по генетике сдать до 21.11 18:00.")
        approve_reply_draft(self.user, d1.reply_draft["id"])
        reject_reply_draft(self.user, d2.reply_draft["id"])

        client = TestClient(app)
        headers = {"Authorization": f"Bearer {self.token}"}
        r_ops = client.get("/api/runtime/operations", headers=headers)
        self.assertEqual(r_ops.status_code, 200, r_ops.text)
        body = r_ops.json()
        self.assertIn("pilot_funnel", body)
        funnel = body["pilot_funnel"]
        counters = funnel["counters"]
        self.assertEqual(set(counters.keys()), set(FUNNEL_METRICS))
        self.assertEqual(counters["chat_candidates_extracted"], 2)
        self.assertEqual(counters["cross_chat_duplicates_merged"], 1)
        self.assertEqual(counters["proposals_confirmed"], 1)
        self.assertEqual(counters["proposals_rejected"], 1)
        self.assertEqual(counters["drafts_created"], 2)
        self.assertEqual(counters["drafts_edited"], 1)
        self.assertEqual(counters["drafts_edited_and_approved"], 1)
        self.assertEqual(counters["drafts_rejected"], 1)
        self.assertAlmostEqual(funnel["rates"]["proposal_confirm_rate"], 0.5)
        self.assertAlmostEqual(funnel["rates"]["draft_approve_rate"], 0.5)
        self.assertAlmostEqual(funnel["rates"]["draft_edit_rate"], 1.0)
        # Zero PII guarantee
        serialized = json.dumps(funnel)
        self.assertNotIn(self.user, serialized)
        self.assertNotIn("Биология", serialized)

        # Erasure removes both `chat_public_notes` and `pilot_funnel_counters`
        add_chat_public_note(self.user, "Temp", "Note body", chat_id="-100951")
        with db(write=True) as c:
            request_erasure(c, self.user)
        erased = await erase_account(self.user)
        self.assertEqual(erased["status"], "completed")
        with closing(sqlite3.connect(self.db_path)) as raw:
            for tbl in ("chat_public_notes", "pilot_funnel_counters"):
                self.assertEqual(
                    raw.execute(
                        f"SELECT COUNT(*) FROM {tbl} WHERE user_id=?", (self.user,)
                    ).fetchone()[0],
                    0,
                )


if __name__ == "__main__":
    unittest.main()
